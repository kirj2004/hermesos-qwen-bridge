"""SQLite-хранилище магазинов (Shop) с шифрованием секретов.

Заменяет прежний in-memory + JSON-стор: онбординг терялся после рестарта
uvicorn, потому что `data/shops.json` не переживал перезапуск процесса
(а при нескольких воркерах ещё и расходился между ними).

Теперь магазины лежат в основной БД (таблица `shops`, модель `db.Shop`),
а секреты доступа (WB/Ozon api_key, Яндекс oauth_token) шифруются Fernet
и в БД попадают только как токены. В логи секреты не пишутся никогда —
только маска вида `abcd...wxyz`.

Ключ шифрования берётся из переменной окружения `SHOP_ENCRYPTION_KEY`
(base64-строка Fernet). Если её нет — ключ генерируется один раз и
сохраняется в `data/.shop_encryption_key` (каталог `data/` в .gitignore),
чтобы пережить рестарт. Для тестов ключ задаётся через ту же переменную.

Публичный API (async, требует сессию):

    shop = await save_shop(db, user_id, marketplace, api_key, shop)
    shops = await get_shops(db, user_id)
    shop = await get_shop(db, shop_uid)

Легаси-API (без сессии, для совместимости с онбордингом):
`save`, `get`, `get_by_id`, `list_by_user`, `clear` — работают через
сессию из `CRM_DB_PATH`.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .db import Shop, ShopStatus, create_db, get_engine, get_session_maker

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent / "data"
LEGACY_SHOPS_PATH = DATA_DIR / "shops.json"
_KEY_PATH = DATA_DIR / ".shop_encryption_key"

# Секрет, который шифруется отдельным полем (остальное — в JSON).
PRIMARY_SECRET_FIELD: dict[str, str] = {
    "wb": "api_key",
    "ozon": "api_key",
    "yam": "oauth_token",
}

# Ключ на время процесса: если запись на диск недоступна (read-only FS),
# приложение продолжит работать, но данные переживут только этот процесс.
_ephemeral_key: bytes | None = None

# Пути к БД, для которых таблицы уже созданы (create_all идемпотентен,
# но вызывать его на каждый запрос незачем).
_initialized_paths: set[str] = set()

_lock = asyncio.Lock()


# ── Шифрование ──────────────────────────────────────────────────────────────


def _load_or_create_key() -> bytes:
    """Возвращает Fernet-ключ: env → файл → сгенерированный на процесс."""
    global _ephemeral_key

    env_key = os.getenv("SHOP_ENCRYPTION_KEY", "").strip()
    if env_key:
        return env_key.encode()

    if _KEY_PATH.exists():
        try:
            stored = _KEY_PATH.read_text(encoding="utf-8").strip()
            if stored:
                return stored.encode()
        except OSError as e:
            logger.warning("Не удалось прочитать ключ шифрования: %s", e)

    key = Fernet.generate_key()
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _KEY_PATH.write_text(key.decode(), encoding="utf-8")
        _KEY_PATH.chmod(0o600)
    except OSError as e:
        logger.warning(
            "Не удалось сохранить ключ шифрования на диск (%s); "
            "использую ключ на время процесса",
            e,
        )
        _ephemeral_key = key
    return key


def _get_fernet() -> Fernet:
    """Fernet с ключом из окружения/файла."""
    return Fernet(_load_or_create_key())


def encrypt_secret(plaintext: str) -> str:
    """Шифрует секрет. Пустая строка остаётся пустой."""
    if not plaintext:
        return ""
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(token: str | None) -> str:
    """Расшифровывает секрет. Бросает ValueError на повреждённый токен."""
    if not token:
        return ""
    try:
        return _get_fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ValueError("Не удалось расшифровать секрет магазина") from e


def mask_secret(plaintext: str) -> str:
    """Маска секрета для логов и API-ответов: abcd...wxyz."""
    if not plaintext:
        return ""
    if len(plaintext) <= 8:
        return "*" * len(plaintext)
    return f"{plaintext[:4]}…{plaintext[-4:]}"


def hash_seller_id(seller_id: str) -> str:
    """SHA-256 хэш seller_id — сырой идентификатор не храним."""
    if not seller_id:
        return ""
    return hashlib.sha256(seller_id.encode()).hexdigest()


def encrypt_access_data(data: dict[str, Any]) -> str:
    """Шифрует JSON с полями доступа (без основного секрета)."""
    if not data:
        return ""
    return encrypt_secret(json.dumps(data, ensure_ascii=False, sort_keys=True))


def decrypt_access_data(shop: Shop) -> dict[str, Any]:
    """Собирает поля доступа магазина, расшифровывая основной секрет.

    Возвращает словарь в формате прежнего in-memory стора:
    {"shop_id": ..., "api_key": ...} и т.п.
    """
    result: dict[str, Any] = {}
    if shop.access_data_encrypted:
        try:
            result = json.loads(decrypt_secret(shop.access_data_encrypted))
        except (ValueError, json.JSONDecodeError) as e:
            logger.warning("Повреждены access_data магазина %s: %s", shop.shop_uid, e)
            result = {}

    secret_field = PRIMARY_SECRET_FIELD.get(shop.marketplace, "api_key")
    if shop.api_key_encrypted:
        try:
            result[secret_field] = decrypt_secret(shop.api_key_encrypted)
        except ValueError as e:
            logger.warning("Повреждён секрет магазина %s: %s", shop.shop_uid, e)

    if shop.shop_ref:
        result.setdefault("shop_id", shop.shop_ref)
    return result


# ── Публичный API (с сессией) ───────────────────────────────────────────────


async def _unique_shop_uid(db: AsyncSession, attempts: int = 5) -> str:
    """Свободный shop_uid (unique-индекс ix_shops_shop_uid).

    uuid4().hex[:16] даёт 64 бита — коллизия практически невозможна, но
    подключение не должно падать из-за IntegrityError: сверяемся с БД.
    """
    for _ in range(attempts):
        candidate = uuid.uuid4().hex[:16]
        taken = await db.scalar(select(Shop.id).where(Shop.shop_uid == candidate))
        if taken is None:
            return candidate
    raise RuntimeError("Не удалось сгенерировать уникальный shop_uid")


async def save_shop(
    db: AsyncSession,
    user_id: str,
    marketplace: str,
    api_key: str,
    shop: dict[str, Any] | None = None,
    *,
    access_level: str = "read",
    categories: list[str] | None = None,
    api_token_expires_at: datetime | None = None,
    api_token_issued_at: datetime | None = None,
    api_client_id: str | None = None,
    force_new: bool = False,
) -> Shop:
    """Сохраняет магазин в БД. Возвращает модель Shop.

    Args:
        db: активная async-сессия.
        user_id: идентификатор пользователя портала (user_<shop_id>).
        marketplace: wb | ozon | yam.
        api_key: основной секрет МП (api_key / oauth_token).
        shop: прочие поля доступа (shop_id, client_id, campaign_id).
        force_new: создать новую запись даже если магазин уже существует.

    Повторное подключение того же МП тем же пользователем обновляет
    существующую запись, а не создаёт дубль.
    """
    marketplace = (marketplace or "").lower()
    extra = dict(shop or {})
    shop_ref = str(extra.pop("shop_id", "") or "") or None
    seller_id = str(extra.get("seller_id", "") or "") or shop_ref or ""

    existing = None if force_new else await db.scalar(
        select(Shop).where(Shop.user_id == user_id, Shop.marketplace == marketplace)
    )

    row = existing or Shop(shop_uid=await _unique_shop_uid(db), user_id=user_id)
    row.marketplace = marketplace
    row.shop_ref = shop_ref
    row.shop_name = extra.pop("shop_name", None) or row.shop_name
    row.api_key_encrypted = encrypt_secret(api_key or "")
    row.access_data_encrypted = encrypt_access_data(extra)
    row.seller_id_hash = hash_seller_id(seller_id) or row.seller_id_hash
    row.status = ShopStatus.ACTIVE.value
    # Переподключение ранее удалённого магазина снимает soft-delete:
    # иначе запись навсегда осталась бы скрытой в списке (deleted_at IS NOT NULL).
    row.deleted_at = None

    # Ozon-специфичные поля
    if api_client_id is not None:
        row.api_client_id = api_client_id

    # WB-спеичные поля (сессия 8, WB Connect)
    if access_level:
        row.api_token_access_level = access_level
    if categories is not None:
        import json as _json
        row.api_token_categories = _json.dumps(categories, ensure_ascii=False)
    if api_token_expires_at is not None:
        row.api_token_expires_at = api_token_expires_at
    if api_token_issued_at is not None:
        row.api_token_issued_at = api_token_issued_at

    # Ozon-специфичные поля
    if api_client_id is not None:
        row.api_client_id = api_client_id

    if existing is None:
        db.add(row)

    await db.commit()
    await db.refresh(row)
    logger.info(
        "Магазин сохранён: uid=%s user=%s mp=%s key=%s",
        row.shop_uid,
        user_id,
        marketplace,
        mask_secret(api_key or ""),
    )
    return row


async def get_shops(
    db: AsyncSession,
    user_id: str,
    *,
    include_disconnected: bool = False,
    include_deleted: bool = False,
) -> list[Shop]:
    """Все магазины пользователя.

    Отключённые (status=DISCONNECTED) скрыты по умолчанию: они остаются
    в БД для аудита и возможного переподключения, но не занимают слот
    в тарифе и не показываются в UI. `include_disconnected=True`
    возвращает и их — для админских и аудиторских выборок.

    Удалённые пользователем (`deleted_at IS NOT NULL`, soft-delete Connect 2.0)
    скрыты всегда, кроме явного `include_deleted=True` — иначе магазин
    «воскресал» бы в списке после удаления.
    """
    stmt = select(Shop).where(Shop.user_id == user_id)
    if not include_deleted:
        stmt = stmt.where(Shop.deleted_at.is_(None))
    if not include_disconnected:
        stmt = stmt.where(Shop.status != ShopStatus.DISCONNECTED.value)
    result = await db.execute(stmt.order_by(Shop.created_at))
    return list(result.scalars().all())


async def get_shop(db: AsyncSession, shop_id: str | int) -> Shop | None:
    """Магазин по shop_uid (строка) или первичному ключу (int)."""
    if isinstance(shop_id, int) or (isinstance(shop_id, str) and shop_id.isdigit()):
        return await db.get(Shop, int(shop_id))
    return await db.scalar(select(Shop).where(Shop.shop_uid == str(shop_id)))


async def remove_shop(db: AsyncSession, shop_uid: str, user_id: str) -> Shop:
    """Отключает магазин мягко (soft-delete): status → DISCONNECTED.

    Запись НЕ удаляется физически: остаётся 30 дней, чтобы владелец мог
    переподключиться без потери истории X-ray. Физическую зачистку старше
    30 дней делает tools/cleanup_disconnected_shops.py (§14, systemd timer).

    Момент отключения берётся из `updated_at` (у модели `onupdate`) —
    отдельной колонки `disconnected_at` нет, чтобы не трогать схему
    ради одного timestamp.

    Идемпотентна: повторный вызов на уже отключённом магазине не падает.

    Args:
        db: активная async-сессия.
        shop_uid: публичный идентификатор магазина.
        user_id: владелец, запрашивающий отключение.

    Returns:
        Отключённую (или уже отключённую) модель Shop.

    Raises:
        LookupError: магазина с таким shop_uid нет.
        PermissionError: магазин принадлежит другому пользователю.
    """
    row = await get_shop(db, shop_uid)
    if row is None:
        raise LookupError(f"Магазин не найден: {shop_uid}")
    if row.user_id != user_id:
        raise PermissionError("Магазин принадлежит другому пользователю")

    if row.status != ShopStatus.DISCONNECTED.value:
        row.status = ShopStatus.DISCONNECTED.value
        await db.commit()
        await db.refresh(row)
        logger.info(
            "Магазин отключён (soft-delete): uid=%s user=%s mp=%s",
            row.shop_uid,
            user_id,
            row.marketplace,
        )
    return row


async def soft_delete_shop(db: AsyncSession, shop_uid: str, user_id: str) -> Shop:
    """Удаляет магазин из кабинета мягко: `deleted_at` + status → DELETED.

    Строка НЕ удаляется физически: история X-ray и платежей остаётся
    целой, а `get_shops` прячет такие записи (фильтр `deleted_at IS NULL`).
    Повторное подключение того же МП тем же пользователем снимает
    soft-delete (см. `save_shop`).

    Args:
        db: активная async-сессия.
        shop_uid: публичный идентификатор магазина.
        user_id: владелец, запрашивающий удаление.

    Returns:
        Удалённую (или уже удалённую) модель Shop.

    Raises:
        LookupError: магазина с таким shop_uid нет.
        PermissionError: магазин принадлежит другому пользователю.
    """
    row = await get_shop(db, shop_uid)
    if row is None:
        raise LookupError(f"Магазин не найден: {shop_uid}")
    if row.user_id != user_id:
        raise PermissionError("Магазин принадлежит другому пользователю")

    if row.deleted_at is None:
        row.deleted_at = datetime.now(UTC)
        row.status = ShopStatus.DELETED.value
        await db.commit()
        await db.refresh(row)
        logger.info(
            "Магазин удалён (soft-delete): uid=%s user=%s mp=%s",
            row.shop_uid,
            user_id,
            row.marketplace,
        )
    return row


async def rotate_shop_key(
    db: AsyncSession,
    shop_uid: str,
    user_id: str,
    api_key: str,
    *,
    expires_at: datetime | None = None,
) -> Shop:
    """Ротация ключа доступа магазина: новый секрет + новый срок жизни.

    Секрет шифруется тем же путём, что и при подключении (`encrypt_secret`),
    в БД открытым текстом не попадает. Валидацию ключа у маркетплейса
    делает вызывающий код (роут) — стор только персистит результат.

    Args:
        db: активная async-сессия.
        shop_uid: публичный идентификатор магазина.
        user_id: владелец, запрашивающий ротацию.
        api_key: новый секрет (api_key / oauth_token).
        expires_at: новый срок жизни ключа; None — оставить прежний.

    Returns:
        Обновлённую модель Shop.

    Raises:
        LookupError: магазина с таким shop_uid нет.
        PermissionError: магазин принадлежит другому пользователю.
        ValueError: пустой api_key.
    """
    if not (api_key or "").strip():
        raise ValueError("api_key не может быть пустым")

    row = await get_shop(db, shop_uid)
    if row is None:
        raise LookupError(f"Магазин не найден: {shop_uid}")
    if row.user_id != user_id:
        raise PermissionError("Магазин принадлежит другому пользователю")

    row.api_key_encrypted = encrypt_secret(api_key)
    if expires_at is not None:
        row.expires_at = expires_at
    row.status = ShopStatus.ACTIVE.value
    row.last_error = None
    await db.commit()
    await db.refresh(row)
    logger.info(
        "Ключ магазина ротирован: uid=%s user=%s mp=%s key=%s",
        row.shop_uid,
        user_id,
        row.marketplace,
        mask_secret(api_key),
    )
    return row


# ── Легаси-API (без сессии) ─────────────────────────────────────────────────


def _legacy_db_path() -> str:
    """Путь к БД для легаси-вызовов без явной сессии."""
    return os.getenv("CRM_DB_PATH", str(DATA_DIR / "crm.db"))


async def _legacy_session() -> tuple[Any, AsyncSession]:
    """Создаёт engine + сессию для легаси-вызова, гарантируя наличие таблиц."""
    path = _legacy_db_path()
    if path not in _initialized_paths:
        await create_db(path)
        _initialized_paths.add(path)
    engine = get_engine(path)
    return engine, get_session_maker(engine)()


async def save(user_id: str, marketplace: str, access_data: dict[str, Any]) -> str:
    """Легаси: сохраняет магазин и возвращает shop_uid.

    Совместим с прежним контрактом save(user_id, marketplace, access_data).
    """
    marketplace = (marketplace or "").lower()
    data = dict(access_data or {})
    secret_field = PRIMARY_SECRET_FIELD.get(marketplace, "api_key")
    api_key = str(data.pop(secret_field, "") or "")

    async with _lock:
        engine, session = await _legacy_session()
        try:
            async with session:
                row = await save_shop(session, user_id, marketplace, api_key, data)
                return row.shop_uid
        finally:
            await engine.dispose()


async def get(user_id: str, marketplace: str) -> Shop | None:
    """Легаси: магазин пользователя на данном МП."""
    async with _lock:
        engine, session = await _legacy_session()
        try:
            async with session:
                return await session.scalar(
                    select(Shop).where(
                        Shop.user_id == user_id,
                        Shop.marketplace == (marketplace or "").lower(),
                    )
                )
        finally:
            await engine.dispose()


async def get_by_id(shop_id: str) -> Shop | None:
    """Легаси: магазин по shop_uid."""
    async with _lock:
        engine, session = await _legacy_session()
        try:
            async with session:
                return await get_shop(session, shop_id)
        finally:
            await engine.dispose()


async def list_by_user(user_id: str) -> list[Shop]:
    """Легаси: все магазины пользователя."""
    async with _lock:
        engine, session = await _legacy_session()
        try:
            async with session:
                return await get_shops(session, user_id)
        finally:
            await engine.dispose()


async def clear() -> None:
    """Легаси: удаляет все магазины (для тестов)."""
    async with _lock:
        engine, session = await _legacy_session()
        try:
            async with session:
                await session.execute(delete(Shop))
                await session.commit()
        finally:
            await engine.dispose()


# ── Миграция из JSON (§14) ──────────────────────────────────────────────────


def load_legacy_json(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Читает прежний data/shops.json. Пустой dict, если файла нет."""
    source = path or LEGACY_SHOPS_PATH
    if not source.exists():
        return {}
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Не удалось прочитать %s: %s", source, e)
        return {}
    return raw if isinstance(raw, dict) else {}


async def migrate_from_json(db: AsyncSession, path: Path | None = None) -> dict[str, int]:
    """Переносит записи из shops.json в БД.

    Идемпотентна: магазин, уже присутствующий в БД (по user+marketplace),
    пропускается. Возвращает счётчики {"migrated": n, "skipped": m}.
    """
    legacy = load_legacy_json(path)
    migrated = 0
    skipped = 0

    for record in legacy.values():
        if not isinstance(record, dict):
            continue
        user_id = str(record.get("user_id", "") or "")
        marketplace = str(record.get("marketplace", "") or "").lower()
        if not user_id or not marketplace:
            skipped += 1
            continue

        exists = await db.scalar(
            select(Shop).where(Shop.user_id == user_id, Shop.marketplace == marketplace)
        )
        if exists is not None:
            skipped += 1
            continue

        access = dict(record.get("access_data", {}) or {})
        secret_field = PRIMARY_SECRET_FIELD.get(marketplace, "api_key")
        api_key = str(access.pop(secret_field, "") or "")
        await save_shop(db, user_id, marketplace, api_key, access)
        migrated += 1

    logger.info("Миграция shops.json: перенесено %s, пропущено %s", migrated, skipped)
    return {"migrated": migrated, "skipped": skipped}