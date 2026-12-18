"""FastAPI-приложение CRM: 10 маршрутов + HTTP Basic Auth."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .api.metrics import router as alerts_metrics_router
from .db import (
    Client,
    Lead,
    LeadSource,
    LeadStatus,
    MarketplaceSnapshot,
    Order,
    OrderStatus,
    User,
)
from .db_context import init_db

# ── Конфигурация ────────────────────────────────────────────────────────────

CRM_DATA_DIR = Path(__file__).resolve().parent / "data"
DB_PATH = CRM_DATA_DIR / "crm.db"

# ── Pydantic-схемы ──────────────────────────────────────────────────────────


class LeadCreate(BaseModel):
    source: LeadSource
    contact: str = Field(min_length=1, max_length=255)
    nm_id: str | None = Field(default=None, max_length=50)
    service_interest: str | None = Field(default=None, max_length=10)
    notes: str | None = None


class LeadUpdate(BaseModel):
    status: LeadStatus | None = None
    notes: str | None = None


class LeadConvert(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    inn: str | None = Field(default=None, max_length=20)


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    contact: str = Field(min_length=1, max_length=255)
    inn: str | None = Field(default=None, max_length=20)


class OrderCreate(BaseModel):
    client_id: int
    service_n: str = Field(min_length=1, max_length=10)
    price: float = Field(gt=0)


class OrderUpdate(BaseModel):
    status: OrderStatus
    pdf_path: str | None = Field(default=None, max_length=500)
    feedback_score: int | None = Field(default=None, ge=1, le=5)


# ── Схемы Trial / Subscription / Auth ───────────────────────────────────────


class TrialActivate(BaseModel):
    user_id: int = Field(gt=0)
    pattern: str = Field(default="A", pattern="^[AB]$")
    score: int = Field(default=30, ge=0, le=100)
    base_tier: str | None = None
    subscription_days: int | None = Field(default=None, gt=0)


class TrialExtend(BaseModel):
    user_id: int = Field(gt=0)
    reason: str = Field(min_length=1)


class TrialPause(BaseModel):
    user_id: int = Field(gt=0)
    days: int = Field(default=14, ge=1, le=14)


class SubscriptionUpgrade(BaseModel):
    user_id: int = Field(gt=0)
    new_tier: str = Field(min_length=1)
    current_tier: str = Field(default="start")
    # Оставлены для обратной совместимости: с persistence остаток
    # периода берётся из БД, а не из запроса.
    days_left: int | None = Field(default=None, ge=0)
    total_days: int | None = Field(default=None, gt=0)
    is_b2b: bool = False


class SubscriptionDowngrade(BaseModel):
    user_id: int = Field(gt=0)
    new_tier: str = Field(min_length=1)
    # Оставлен для обратной совместимости: с persistence текущий
    # тариф берётся из БД.
    current_tier: str | None = None
    ends_at: str | None = None


class MicroTxRequest(BaseModel):
    user_id: int = Field(gt=0)
    feature_count: int = Field(gt=0, le=50)


# ── Приложение ──────────────────────────────────────────────────────────────

from .logging_config import (  # noqa: E402
    get_logger,
    hash_user_id,
    set_correlation_id,
    setup_logging,
)

setup_logging(level=os.getenv("LOG_LEVEL", "INFO"), log_path=os.getenv("LOG_PATH") or None)
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db(app)

    # Запускаем фоновый мониторинг платёжных провайдеров
    from .billing_monitor import start_monitor
    monitor_task = start_monitor()
    app.state.billing_monitor_task = monitor_task

    # Запускаем фоновый мониторинг сервисов (health checks + TG alerts)
    from .monitoring import get_monitoring_service
    monitoring_service = get_monitoring_service()
    app.state.monitoring_service = monitoring_service

    # Lifecycle drip campaigns (APScheduler)
    from .lifecycle import start_lifecycle_scheduler, stop_lifecycle_scheduler
    await start_lifecycle_scheduler()

    # Action Gateway: повтор рекомендаций, зависших в «applying» (после OOM/деплоя).
    # Первый проход выполняется сразу при старте, затем раз в минуту.
    from .services.action_gateway import start_stuck_actions_worker
    stuck_actions_task = start_stuck_actions_worker(app.state.db_session_factory)
    app.state.stuck_actions_task = stuck_actions_task

    yield

    # Отменяем задачи при shutdown
    stuck_actions_task.cancel()
    with suppress(asyncio.CancelledError):
        await stuck_actions_task
    monitor_task.cancel()
    with suppress(asyncio.CancelledError):
        await monitor_task

    await stop_lifecycle_scheduler()


app = FastAPI(title="CRM API", version="0.1.0", lifespan=lifespan)

from .auth_helpers import ADMIN_PASSWORD, ADMIN_USERNAME, verify_credentials  # noqa: E402, F401
from .subscription import check_feature_access  # noqa: E402

ADMIN_USER = ADMIN_USERNAME  # алиас: tests/test_crm_api.py + test_onboarding.py

# CORS middleware — разрешаем только наш домен (P1 из security audit)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://hermesos.ru",
        "https://www.hermesos.ru",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def structured_logging_middleware(request: Request, call_next):
    """JSON-логирование запроса: correlation_id, latency_ms, без PII."""
    import time
    import uuid

    correlation_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    set_correlation_id(correlation_id)
    request.state.correlation_id = correlation_id

    started = time.perf_counter()
    logger.info(
        "request.start",
        extra={
            "path": request.url.path,
            "method": request.method,
            "correlation_id": correlation_id,
        },
    )
    try:
        response = await call_next(request)
    except Exception:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.exception(
            "request.error",
            extra={
                "path": request.url.path,
                "method": request.method,
                "status": 500,
                "latency_ms": latency_ms,
                "correlation_id": correlation_id,
            },
        )
        raise

    latency_ms = round((time.perf_counter() - started) * 1000, 2)
    user_id_hash = getattr(request.state, "user_id_hash", None)
    logger.info(
        "request.end",
        extra={
            "path": request.url.path,
            "method": request.method,
            "status": response.status_code,
            "latency_ms": latency_ms,
            "correlation_id": correlation_id,
            "user_id_hash": user_id_hash,
        },
    )
    response.headers["X-Request-ID"] = correlation_id
    return response


def set_request_user(request: Request, user_id: int) -> None:
    """Кладёт SHA-256 хэш user_id в request.state (для логов, без PII)."""
    request.state.user_id_hash = hash_user_id(user_id)

# ── Portal API (auth, workspaces, dashboard, feed, notifications) ────────────

from .api.account import router as account_router  # noqa: E402
from .api.admin_stats import router as admin_stats_router  # noqa: E402
from .api.alerts_callback import router as alerts_callback_router  # noqa: E402
from .api.auth import get_current_user  # noqa: E402
from .api.auth import router as auth_router  # noqa: E402
from .api.billing import router as billing_api_router  # noqa: E402
from .api.dashboard import router as dashboard_router  # noqa: E402
from .api.errors import router as errors_router  # noqa: E402
from .api.feed import router as feed_router  # noqa: E402
from .api.feedback import router as feedback_router  # noqa: E402
from .api.finance_audit import router as finance_audit_router  # noqa: E402
from .api.free_audit import router as free_audit_router  # noqa: E402
from .api.health import router as health_router  # noqa: E402
from .api.insights import router as insights_router  # noqa: E402
from .api.integrations import router as integrations_router  # noqa: E402
from .api.master_products import router as master_products_router  # noqa: E402
from .api.modules import router as modules_router  # noqa: E402
from .api.notifications import router as notifications_router  # noqa: E402
from .api.public_stats import router as public_stats_router  # noqa: E402
from .api.recommendations import router as recommendations_router  # noqa: E402
from .api.reports import router as reports_router  # noqa: E402
from .api.site_events import admin_funnel_router, events_router  # noqa: E402
from .api.site_metrics import admin_router as site_metrics_admin_router  # noqa: E402
from .api.sku_media import router as sku_media_router  # noqa: E402
from .api.subscription import admin_router as subscription_admin_router  # noqa: E402
from .api.subscription import router as subscription_router  # noqa: E402
from .api.workspaces import router as workspace_router  # noqa: E402
from .error_monitor import error_tracking_middleware  # noqa: E402

app.include_router(account_router, prefix="/api/account")
app.include_router(admin_stats_router)
app.include_router(auth_router, prefix="/api/auth")
app.include_router(dashboard_router, prefix="/api/dashboard")
app.include_router(events_router)
app.include_router(admin_funnel_router)
app.include_router(workspace_router, prefix="/api/workspaces")

app.include_router(feed_router, prefix="/api/feed")
app.include_router(notifications_router, prefix="/api/notifications")
app.include_router(free_audit_router)
app.include_router(feedback_router)
app.include_router(health_router)
app.include_router(public_stats_router)
app.include_router(alerts_metrics_router)
app.include_router(alerts_callback_router)
app.include_router(site_metrics_admin_router)
app.include_router(subscription_router, prefix="/api/subscription")
app.include_router(subscription_admin_router)
app.include_router(billing_api_router, prefix="/api/billing")
app.include_router(integrations_router)
app.include_router(errors_router)
app.include_router(reports_router)
app.include_router(modules_router)
app.include_router(finance_audit_router)
app.include_router(master_products_router)
app.include_router(sku_media_router)
app.include_router(insights_router)
app.include_router(recommendations_router)

# Error tracking middleware
app.middleware("http")(error_tracking_middleware)

from .phone_auth import router as phone_auth_router  # noqa: E402

app.include_router(phone_auth_router, prefix="/api/auth/phone")

from .db_context import get_db  # noqa: E402

# verify_credentials импортирован из auth_helpers — единая реализация

# ── Маршруты ─────────────────────────────────────────────────────────────────


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.post("/api/leads", status_code=status.HTTP_201_CREATED)
async def create_lead(
    body: LeadCreate,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    lead = Lead(
        source=body.source,
        contact=body.contact,
        nm_id=body.nm_id,
        service_interest=body.service_interest,
        notes=body.notes,
        status=LeadStatus.new,
    )
    db.add(lead)
    await db.commit()
    await db.refresh(lead)
    return {"id": lead.id, "status": lead.status.value}


@app.get("/api/leads")
async def list_leads(
    status: LeadStatus | None = None,
    source: LeadSource | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    stmt = select(Lead)
    if status:
        stmt = stmt.where(Lead.status == status)
    if source:
        stmt = stmt.where(Lead.source == source)
    stmt = stmt.order_by(Lead.created_at.desc()).limit(limit)
    result = await db.execute(stmt)
    leads = result.scalars().all()
    return [
        {
            "id": lead.id,
            "source": lead.source.value,
            "contact": lead.contact,
            "status": lead.status.value,
            "created_at": lead.created_at.isoformat() if lead.created_at else None,
        }
        for lead in leads
    ]


@app.patch("/api/leads/{lead_id}")
async def update_lead(
    lead_id: int,
    body: LeadUpdate,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    lead = await db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Лид не найден")
    if body.status is not None:
        lead.status = body.status
    if body.notes is not None:
        lead.notes = body.notes
    lead.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(lead)
    return {
        "id": lead.id,
        "status": lead.status.value,
        "updated_at": lead.updated_at.isoformat() if lead.updated_at else None,
    }


@app.post("/api/leads/{lead_id}/convert")
async def convert_lead(
    lead_id: int,
    body: LeadConvert,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    lead = await db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Лид не найден")
    if lead.status == LeadStatus.converted:
        raise HTTPException(status_code=400, detail="Лид уже конвертирован")

    name = body.name or lead.contact
    client = Client(name=name, contact=lead.contact, inn=body.inn)
    db.add(client)
    await db.flush()

    lead.status = LeadStatus.converted
    lead.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(client)
    return {"client_id": client.id}


@app.post("/api/clients", status_code=status.HTTP_201_CREATED)
async def create_client(
    body: ClientCreate,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    client = Client(name=body.name, contact=body.contact, inn=body.inn)
    db.add(client)
    await db.commit()
    await db.refresh(client)
    return {"id": client.id}


@app.get("/api/clients/{client_id}")
async def get_client(
    client_id: int,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    client = await db.get(Client, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    orders_stmt = select(Order).where(Order.client_id == client_id).order_by(Order.created_at.desc())
    orders_result = await db.execute(orders_stmt)
    orders = orders_result.scalars().all()
    return {
        "client": client.to_dict(),
        "orders": [order.to_dict() for order in orders],
    }


@app.post("/api/orders", status_code=status.HTTP_201_CREATED)
async def create_order(
    body: OrderCreate,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    client = await db.get(Client, body.client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    order = Order(
        client_id=body.client_id,
        service_n=body.service_n,
        price=body.price,
        status=OrderStatus.new,
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return {"id": order.id, "status": order.status.value}


@app.patch("/api/orders/{order_id}/status")
async def update_order_status(
    order_id: int,
    body: OrderUpdate,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    order = await db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")

    order.status = body.status
    if body.pdf_path is not None:
        order.pdf_path = body.pdf_path
    if body.feedback_score is not None:
        order.feedback_score = body.feedback_score
    if body.status == OrderStatus.delivered:
        order.delivered_at = datetime.now(UTC)

    if body.status == OrderStatus.paid:
        client = await db.get(Client, order.client_id)
        if client:
            client.total_orders += 1
            client.total_revenue += order.price
            now = datetime.now(UTC)
            if client.first_order_at is None:
                client.first_order_at = now
            client.last_order_at = now

    await db.commit()
    await db.refresh(order)
    return {
        "id": order.id,
        "status": order.status.value,
        "updated_at": datetime.now(UTC).isoformat(),
    }


@app.get("/api/analytics/funnel")
async def funnel(
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    leads_count = await db.scalar(select(func.count(Lead.id))) or 0
    converted_count = await db.scalar(
        select(func.count(Lead.id)).where(Lead.status == LeadStatus.converted)
    ) or 0
    clients_count = await db.scalar(select(func.count(Client.id))) or 0
    orders_count = await db.scalar(select(func.count(Order.id))) or 0

    # Повторные заказы: клиенты с 2+ заказами
    repeat_result = await db.execute(
        select(func.count()).select_from(
            select(Order.client_id)
            .group_by(Order.client_id)
            .having(func.count(Order.id) >= 2)
            .subquery()
        )
    )
    repeats = repeat_result.scalar() or 0

    conv_lead_to_client = (converted_count / leads_count * 100) if leads_count else 0.0
    conv_client_to_order = (orders_count / clients_count * 100) if clients_count else 0.0
    conv_order_to_repeat = (repeats / orders_count * 100) if orders_count else 0.0

    return {
        "leads": leads_count,
        "converted": converted_count,
        "clients": clients_count,
        "orders": orders_count,
        "repeats": repeats,
        "conv_lead_to_client": round(conv_lead_to_client, 2),
        "conv_client_to_order": round(conv_client_to_order, 2),
        "conv_order_to_repeat": round(conv_order_to_repeat, 2),
    }


@app.get("/api/analytics/cohorts")
async def cohorts(
    months: int = Query(default=6, ge=1, le=24),
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    from datetime import timedelta

    now = datetime.now(UTC)
    result = []

    for i in range(months):
        month_start = (now.replace(day=1) - timedelta(days=30 * i)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        month_end = (month_start + timedelta(days=32)).replace(day=1) - timedelta(seconds=1)

        cohort_str = month_start.strftime("%Y-%m")

        clients_in_cohort = await db.scalar(
            select(func.count(Client.id)).where(
                Client.created_at >= month_start,
                Client.created_at < month_end,
            )
        ) or 0

        if clients_in_cohort == 0:
            result.append({"cohort": cohort_str, "clients": 0, "repeat_rate": 0.0})
            continue

        # Повторные заказы в когорте
        repeat_clients = await db.execute(
            select(func.count()).select_from(
                select(Order.client_id)
                .join(Client, Order.client_id == Client.id)
                .where(
                    Client.created_at >= month_start,
                    Client.created_at < month_end,
                )
                .group_by(Order.client_id)
                .having(func.count(Order.id) >= 2)
                .subquery()
            )
        )
        repeat_count = repeat_clients.scalar() or 0
        repeat_rate = round(repeat_count / clients_in_cohort * 100, 2)

        result.append({
            "cohort": cohort_str,
            "clients": clients_in_cohort,
            "repeat_rate": repeat_rate,
        })

    return list(reversed(result))


# ── Маршруты Trial / Subscription / Auth (persistence) ───────────────────────


@app.post("/api/trial/activate")
async def trial_activate(
    body: TrialActivate,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Активирует trial по Pattern A или B и сохраняет в БД."""
    from datetime import timedelta

    from .trial import TrialError, activate_trial

    sub_days = body.subscription_days or 30
    try:
        trial = await activate_trial(
            db,
            user_id=body.user_id,
            pattern=body.pattern,
            score=body.score,
            base_tier=body.base_tier,
            subscription_ends_at=datetime.now(UTC) + timedelta(days=sub_days),
        )
    except TrialError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return trial.to_dict()


@app.post("/api/trial/extend")
async def trial_extend(
    body: TrialExtend,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Продлевает trial в БД за полезное действие."""
    from .trial import TrialError, extend_trial

    try:
        trial = await extend_trial(db, body.user_id, reason=body.reason)
    except TrialError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return trial.to_dict()


@app.post("/api/trial/pause")
async def trial_pause(
    body: TrialPause,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Ставит trial на паузу в БД (один раз, до 14 дней)."""
    from .trial import TrialError, pause_trial

    try:
        trial = await pause_trial(db, body.user_id, body.days)
    except TrialError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return trial.to_dict()


@app.get("/api/trial/status")
async def trial_status(
    user_id: int = Query(gt=0),
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Активный trial пользователя (или null)."""
    from .trial import get_active_trial

    trial = await get_active_trial(db, user_id)
    if trial is None:
        return {"trial": None}
    return {"trial": trial.to_dict()}


@app.post("/api/subscription/upgrade")
async def subscription_upgrade(
    body: SubscriptionUpgrade,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Апгрейд подписки в БД с pro-rata доплатой."""
    from .subscription import SubscriptionError, upgrade

    try:
        sub = await upgrade(
            db,
            body.user_id,
            body.new_tier,
            current_tier=body.current_tier,
        )
    except SubscriptionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return sub.to_dict()


@app.post("/api/subscription/downgrade")
async def subscription_downgrade(
    body: SubscriptionDowngrade,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Даунгрейд подписки в БД."""
    from .subscription import SubscriptionError, downgrade

    if body.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Нельзя изменить подписку другого пользователя")

    try:
        sub = await downgrade(db, body.user_id, body.new_tier)
    except SubscriptionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return sub.to_dict()


@app.post("/api/subscription/micro-tx")
async def subscription_micro_tx(
    body: MicroTxRequest,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Микротранзакция в БД: подключает фичи к подписке."""
    from .subscription import SubscriptionError, add_micro_tx

    try:
        sub = await add_micro_tx(db, body.user_id, body.feature_count)
    except SubscriptionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return sub.to_dict()


@app.get("/api/admin/trial-analytics")
async def admin_trial_analytics(
    _: str = Depends(verify_credentials),
    db: AsyncSession = Depends(get_db),  # noqa: B008
):
    """Аналитика trial для панели владельца (§14)."""
    from .trial import get_trial_analytics

    return await get_trial_analytics(db)


@app.get("/api/admin/snapshots")
async def admin_snapshots(
    shop_uid: str | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    _: str = Depends(verify_credentials),
    db: AsyncSession = Depends(get_db),  # noqa: B008
):
    """Список последних snapshot для панели владельца (§14)."""
    from sqlalchemy import select

    stmt = select(MarketplaceSnapshot)
    if shop_uid:
        stmt = stmt.where(MarketplaceSnapshot.shop_uid == shop_uid)
    stmt = stmt.order_by(MarketplaceSnapshot.snapshot_date.desc()).limit(limit)

    result = await db.execute(stmt)
    snapshots = result.scalars().all()

    return [
        {
            "id": s.id,
            "shop_uid": s.shop_uid,
            "marketplace": s.marketplace,
            "snapshot_date": s.snapshot_date.isoformat() if s.snapshot_date else None,
            "sku_count": s.sku_count,
            "revenue": str(s.revenue) if s.revenue is not None else None,
            "avg_price": str(s.avg_price) if s.avg_price is not None else None,
            "rating": s.rating,
            "created_at": s.created_at.isoformat() if s.created_at else None,
        }
        for s in snapshots
    ]


# ── Маршруты Billing / Invoice / Webhook ─────────────────────────────────────


class BillingStartRequest(BaseModel):
    user_id: int | None = Field(default=None, gt=0)
    tier: str = Field(min_length=1)
    period_months: int = Field(default=1, ge=1, le=12)
    payment_method: str = Field(default="card", pattern="^(card|b2b)$")
    return_url: str | None = None
    provider: str | None = None


class BillingCancelRequest(BaseModel):
    user_id: int = Field(gt=0)
    immediate: bool = False


class InvoiceRequest(BaseModel):
    user_id: int = Field(gt=0)
    tier: str = Field(min_length=1)
    period_months: int = Field(default=1, ge=1, le=12)


@app.post("/api/billing/start")
async def billing_start(
    body: BillingStartRequest,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Начинает подписку: создаёт платёж (card) или счёт (b2b).

    Провайдер выбирается полем `provider` ("yookassa" | "tbank").
    Если поле не задано — берётся DEFAULT_PAYMENT_PROVIDER.
    Неизвестный или ненастроенный провайдер → 503.
    """
    from .billing import start_subscription
    from .payment_provider import default_provider_name, get_payment_provider

    if os.getenv("PAYMENTS_ENABLED", "true").lower() not in ("true", "1", "yes"):
        raise HTTPException(status_code=503, detail="Оплата временно недоступна")

    provider_name = body.provider or default_provider_name()

    try:
        provider = get_payment_provider(provider_name)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not provider.is_configured():
        raise HTTPException(
            status_code=503,
            detail=f"{provider_name} не настроен",
        )

    target_user_id = body.user_id if body.user_id is not None else current_user.id
    if body.user_id is not None and body.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="user_id mismatch")

    return await start_subscription(
        db,
        target_user_id,
        body.tier,
        payment_method=body.payment_method,
        return_url=os.getenv("SUBSCRIPTION_RETURN_URL", "").strip(),
        provider=provider,
        period_months=body.period_months,
    )


@app.get("/api/billing/providers")
async def billing_providers():
    """Список платёжных провайдеров и их статус конфигурации."""
    from .payment_provider import get_available_providers

    return {"providers": get_available_providers()}


@app.get("/api/billing/providers/{name}/health")
async def billing_provider_health(name: str):
    """TCP-пинг API провайдера (§14)."""
    from .payment_provider import check_provider_health

    return await check_provider_health(name)


@app.get("/api/billing/history")
async def billing_history(
    user_id: int | None = Query(default=None, gt=0),
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """История платежей пользователя.

    user_id необязателен: если не передан — используется current_user.id.
    Если передан — проверяется, что он совпадает с current_user.id.
    """
    from .billing import get_billing_history

    target_user_id = user_id if user_id is not None else current_user.id
    if target_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Нельзя просмотреть чужую историю платежей")

    return await get_billing_history(db, target_user_id)


@app.post("/api/billing/cancel")
async def billing_cancel(
    body: BillingCancelRequest,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Отменяет подписку пользователя."""
    from .billing import cancel_subscription

    if body.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Нельзя отменить подписку другого пользователя")

    return await cancel_subscription(db, body.user_id, immediate=body.immediate)


@app.post("/api/billing/invoice")
async def billing_invoice(
    body: InvoiceRequest,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Генерирует B2B-счёт на оплату."""
    from .billing import TIER_PRICES
    from .invoice import generate_invoice

    if body.tier not in TIER_PRICES:
        raise HTTPException(status_code=400, detail=f"Неизвестный тариф: {body.tier!r}")

    return await generate_invoice(db, body.user_id, body.tier, TIER_PRICES[body.tier], body.period_months)


@app.get("/api/billing/invoice/{invoice_id}")
async def billing_invoice_get(
    invoice_id: int,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Возвращает данные счёта по ID."""
    from .db import Invoice

    invoice = await db.get(Invoice, invoice_id)
    if not invoice:
        raise HTTPException(status_code=404, detail="Счёт не найден")
    return invoice.to_dict()


@app.post("/api/webhooks/yookassa")
async def webhooks_yookassa(
    request: Request,
):
    """Обрабатывает вебхук от YooKassa."""
    from .webhooks_yookassa import handle_yookassa_webhook

    return await handle_yookassa_webhook(request)


# T-Bank webhooks (провайдер-переключатель)
from .webhooks_tbank import router as tbank_webhooks_router  # noqa: E402

app.include_router(tbank_webhooks_router)


@app.post("/api/admin/recurring/run")
async def admin_recurring_run(
    _: str = Depends(verify_credentials),
    db: AsyncSession = Depends(get_db),  # noqa: B008
):
    """Ручной запуск обработки рекуррентных платежей."""
    import os

    from .billing import process_recurring
    from .yookassa_client import YooKassaClient

    shop_id = os.getenv("YOOKASSA_SHOP_ID", "")
    secret_key = os.getenv("YOOKASSA_SECRET_KEY", "")
    if not shop_id or not secret_key:
        raise HTTPException(status_code=503, detail="YooKassa не настроен")

    yookassa = YooKassaClient(shop_id, secret_key)
    return await process_recurring(db, yookassa)


# ── Trial Orchestrator ──────────────────────────────────────────────────────

from .trial_orchestrator import TrialOrchestrator  # noqa: E402


@app.post("/api/admin/daily-trial-check")
async def admin_daily_trial_check(
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Ежедневная проверка trial: reminders + expired."""
    orchestrator = TrialOrchestrator(db)
    return await orchestrator.daily_check_ending_trials()


@app.get("/api/admin/trial-health")
async def admin_trial_health(
    db: AsyncSession = Depends(get_db),  # noqa: B008
    _: str = Depends(verify_credentials),
):
    """Health check trial системы (§14)."""
    from .db import Trial as TrialRow
    from .trial import trial_health_check

    result = await db.execute(select(TrialRow))
    trials = list(result.scalars().all())
    return trial_health_check(trials)


# ── Rate Limit Stats (§14) ──────────────────────────────────────────────────


@app.get("/api/admin/security/rate-limit-stats")
async def admin_rate_limit_stats(
    _: str = Depends(verify_credentials),
):
    """Статистика rate limiting: топ IP за 24ч по количеству отбитых запросов."""
    from .rate_limit import get_rate_limit_stats

    return get_rate_limit_stats()


# ── Email Health Check (§14) ─────────────────────────────────────────────────


@app.get("/api/health/email")
async def health_email():
    """Проверка доступности Unisender API без реальной отправки.

    Returns:
        200 если API доступен, 503 если нет.
    """
    from .emails.unisender import check_unisender_api

    api_key = os.environ.get("UNISENDER_API_KEY", "")
    result = await check_unisender_api(api_key)

    if result["ok"]:
        return {"status": "ok", "provider": "unisender", **result}
    else:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "provider": "unisender", **result},
        )


# ── Онбординг портала HermesOS (X-ray) ─────────────────────────────────────

from .portal_onboarding import router as onboarding_router  # noqa: E402

app.include_router(onboarding_router)

from .api.xray import router as xray_router  # noqa: E402

app.include_router(xray_router)

# Admin Dashboard
from .admin.routes import router as admin_router  # noqa: E402

app.include_router(admin_router)

# Admin static files (Chart.js и пр.)
_ADMIN_STATIC = Path(__file__).resolve().parent / "admin" / "static"
if _ADMIN_STATIC.exists():
    app.mount("/admin/static", StaticFiles(directory=str(_ADMIN_STATIC)), name="admin-static")

# Ozon Webhooks
from .webhooks_ozon import router as ozon_webhooks_router  # noqa: E402

app.include_router(ozon_webhooks_router)

# ── Reviews Reply ─────────────────────────────────────────────────────────────

from .pdn.gateway import PDNGateway  # noqa: E402
from .reviews_classifier import classify_review  # noqa: E402
from .reviews_reply import analyze_reviews, generate_reply  # noqa: E402
from .reviews_wb import sync_all_shops  # noqa: E402


@app.post("/api/reviews/sync")
async def reviews_sync(
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Синхронизация отзывов с WB для всех активных магазинов."""
    result = await sync_all_shops(db)
    return result


@app.get("/api/reviews")
async def reviews_list(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    topic: str | None = None,
    sentiment: str | None = None,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Список отзывов текущего пользователя с фильтрацией и пагинацией."""
    from .db import Review, ReviewSentiment, ReviewTopic

    # Фильтр по текущему пользователю (безопасность)
    query = select(Review).where(Review.user_id == current_user.id)
    count_query = select(func.count(Review.id)).where(Review.user_id == current_user.id)

    if topic:
        query = query.where(Review.topic == ReviewTopic(topic))
        count_query = count_query.where(Review.topic == ReviewTopic(topic))
    if sentiment:
        query = query.where(Review.sentiment == ReviewSentiment(sentiment))
        count_query = count_query.where(Review.sentiment == ReviewSentiment(sentiment))

    # Пагинация: page/page_size → limit/offset
    offset = (page - 1) * page_size
    query = query.order_by(Review.created_at.desc()).limit(page_size).offset(offset)

    result = await db.execute(query)
    reviews = result.scalars().all()

    # Реальное общее количество
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    return {"reviews": [r.to_dict() for r in reviews], "total": total}


@app.post("/api/reviews/{review_id}/classify", status_code=status.HTTP_200_OK)
async def reviews_classify(
    review_id: int,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Классификация отзыва через DeepSeek (requires reviews_reply)."""
    await check_feature_access(db, current_user.id, "reviews_reply", raise_http=True)
    from .db import Review

    review = await db.get(Review, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    gateway = PDNGateway()
    classification = await classify_review(
        text=review.text,
        gateway=gateway,
        db_session=db,
        user_id=review.user_id or 0,
    )

    review.topic = classification["topic"]
    review.sentiment = classification["sentiment"]
    review.urgency = classification["urgency"]
    review.keywords = classification["keywords"]
    await db.commit()

    return {"review_id": review_id, **classification}


@app.post("/api/reviews/{review_id}/reply", status_code=status.HTTP_201_CREATED)
async def reviews_reply(
    review_id: int,
    body: dict,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Генерация шаблонного ответа на отзыв (requires reviews_reply)."""
    await check_feature_access(db, current_user.id, "reviews_reply", raise_http=True)
    tone = body.get("tone", "formal")
    try:
        reply = await generate_reply(db, review_id=review_id, tone=tone)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    await db.commit()
    return reply.to_dict()


@app.post("/api/reviews/{reply_id}/publish", status_code=status.HTTP_200_OK)
async def reviews_publish(
    reply_id: int,
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    """Публикация ответа на WB (requires reviews_reply)."""
    await check_feature_access(db, current_user.id, "reviews_reply", raise_http=True)
    from .db import ReviewReply

    reply = await db.get(ReviewReply, reply_id)
    if not reply:
        raise HTTPException(status_code=404, detail="Reply not found")

    reply.is_published = True
    reply.published_at = datetime.now(UTC)
    await db.commit()

    return {"reply_id": reply_id, "is_published": True}


@app.get("/api/reviews/analytics")
async def reviews_analytics(
    period: str = Query("30d", pattern="^(7d|30d|90d|all)$"),
    db: AsyncSession = Depends(get_db),  # noqa: B008
    current_user: User = Depends(get_current_user),  # noqa: B008
):
    result = await analyze_reviews(db, period=period)
    return result

