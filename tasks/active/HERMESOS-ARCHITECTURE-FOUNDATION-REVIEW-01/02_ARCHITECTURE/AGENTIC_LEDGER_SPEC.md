# AGENTIC_LEDGER_SPEC — от Live Ledger к управляемому действию

Дата: 2026-10-19
Статус: целевая спецификация Ф1.5; подготовка схемы начинается сейчас. Test mode событий разрешается после G1, пилот HITL — после G-demand, а данные новых площадок — после G2. Любые внешние изменения требуют отдельного gate записи в WB API.
Связанные документы: [финансовый аудит](FINANCE_AUDIT_SPEC.md), [целевая архитектура](TARGET_ARCHITECTURE.md), [архитектура админки и агентов](ARCHITECTURE_ADMIN_AND_AGENTS.md), [промпты агентов](AGENTS_SYSTEM_PROMPTS.md), [карта WB API](WB_API_MAP.md), [roadmap](ROADMAP.md).

## Цель и границы

Путь Agentic Commerce OS: **подтверждённый факт Ledger → событие → ограниченный агент → предложение → HITL → Action Gateway → проверка результата**.

Ф1.5 задаёт связку и схему SQLite-очередей. Первый рабочий уровень — L1: агенты создают рекомендации, но не меняют цену, рекламу или ответы на отзывы без явного решения уполномоченного пользователя. Автономное применение и самообучение в MVP не входят. Эта спецификация уточняет общие draft-схемы ARCHITECTURE_ADMIN_AND_AGENTS.md и AGENTS_SYSTEM_PROMPTS.md для пути Ledger → Action. Event Bus использует локальный polling; Kafka/NATS нужны только при измеренном ограничении текущего хранилища.

## Поток Ledger → Action

1. WB sync сохраняет продажу, возврат, финансовые строки и рекламные расходы. Детерминированный сервис пересчитывает Ledger после сохранения/обновления источника.
2. В транзакционном контуре создаётся событие при новом факте/пересечении порога. Повтор sync с теми же входами не создаёт дубль.
3. Poller атомарно забирает событие с lease, проверяет workspace/shop и передаёт агенту минимально нужные данные.
4. Валидатор проверяет JSON, источники, качество, лимиты и версию правила; проверенное предложение сохраняется в hitl_queue.
5. Владелец видит карточку в /admin или Feed: площадку/магазин, товар, исходный факт, качество, предложение, причину, ожидаемый эффект, срок. Можно применить, отредактировать или отклонить.
6. На Apply сервер повторно проверяет права, срок, состояние товара/отзыва и idempotency key. Затем Action Gateway вызывает внешний API.
7. Результат проверяется через API чтения и аудируется. Принятый WB HTTP-запрос сам по себе не означает успешного изменения.
8. Решение пользователя и результат сохраняются; самообучение требует отдельного решения и достаточной выборки.

GET live-sales остаётся read-only. Поскольку Ledger объединяет асинхронные источники, события создаются после пересчёта с revision/hash входов, а не при открытии UI.

## События MVP

Имена и payload версионируются через schema_version. Сохраняются ссылки и краткий снимок фактов, не весь raw API payload.

| Event type | Условие | Подписчик |
|---|---|---|
| ledger.margin_below_threshold | Новая/обновлённая запись record_type='sale'; margin_pct < 5. Дедупликация по строке и revision входов. | Pricing Agent |
| ledger.return_recorded | Новая запись record_type='return'. Возврат требует разбора, но сам по себе не является отзывом и не доказывает причину. | Reputation Agent |
| review.rating_below_threshold | Новый отзыв с rating < 3. Дедупликация по площадке, магазину и review_id. | Reputation Agent |

Для маржинального события: margin_pct = net_profit / priceWithDisc * 100, где net_profit берётся из контракта Ledger, priceWithDisc > 0. Порог соответствует красной зоне; формула и версия расчёта сохраняются.

Минимальный payload:

```json
{
  "ledger_row_id": 781,
  "record_type": "sale",
  "nm_id": 12345678,
  "source_revision": "sha256:...",
  "occurred_at": "2026-10-19T12:00:00Z",
  "currency": "RUB",
  "metrics": {
    "priceWithDisc": 2490.0,
    "forPay": 1350.0,
    "cost": 1200.0,
    "commission": 180.0,
    "logistics": 120.0,
    "advert_cost": 35.0,
    "net_profit": 115.0,
    "margin_pct": 4.62
  },
  "quality": {
    "profit": "estimated",
    "cost": "actual",
    "advert_attribution": "revenue_share_estimate",
    "formula_version": "live-ledger-v1"
  }
}
```

Review event содержит review_id, rating и ссылку на товар; текст загружается при обработке в пределах прав и не дублируется в очереди/логах. Return event содержит ledger_row_id, nm_id, доступную returnReason и качество связи. Нет причины — null, без догадок.

## Структура БД

Целевая SQLite-схема. workspace_id — граница доступа, shop_id — подключённый магазин. Сервис проверяет связь shop↔workspace и membership. Миграция аддитивная, с backup, проверкой на копии БД и планом отката.

### events — transactional outbox и очередь обработки

```sql
CREATE TABLE events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    event_uuid          TEXT NOT NULL UNIQUE,
    workspace_id        INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    shop_id             INTEGER NOT NULL REFERENCES shops(id) ON DELETE RESTRICT,
    event_type          TEXT NOT NULL,
    schema_version      INTEGER NOT NULL DEFAULT 1,
    source_module       TEXT NOT NULL,
    source_entity_type  TEXT NOT NULL,
    source_entity_id    TEXT NOT NULL,
    source_revision     TEXT NOT NULL,
    dedupe_key          TEXT NOT NULL,
    payload_json        TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','processing','done','ignored','dead_letter')),
    attempts            INTEGER NOT NULL DEFAULT 0,
    available_at        TEXT NOT NULL DEFAULT (datetime('now')),
    locked_by           TEXT,
    lease_until         TEXT,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    occurred_at         TEXT,
    processed_at        TEXT,
    last_error_code     TEXT,
    last_error_at       TEXT,
    UNIQUE (workspace_id, shop_id, event_type, dedupe_key)
);
CREATE INDEX ix_events_poll ON events (status, available_at, id);
CREATE INDEX ix_events_workspace_shop_created
    ON events (workspace_id, shop_id, created_at);
```

dedupe_key стабилен для одинакового состояния: source entity + hash нормализованных входов + версии формулы/правила. Новая версия финансовой строки допускает новое событие. Producer пишет событие с исходным фактом или через надёжный outbox после пересчёта. Poller claim-ит pending и просроченные lease, увеличивает attempts, применяет backoff. Consumers идемпотентны. Постоянная ошибка переходит в dead_letter и видна администратору.

### hitl_queue — предложение и ручное решение

```sql
CREATE TABLE hitl_queue (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id             INTEGER NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    shop_id                  INTEGER NOT NULL REFERENCES shops(id) ON DELETE RESTRICT,
    source_event_id           INTEGER NOT NULL REFERENCES events(id) ON DELETE RESTRICT,
    agent_key                TEXT NOT NULL,
    agent_version            TEXT NOT NULL,
    policy_version            TEXT NOT NULL,
    recommendation_key       TEXT NOT NULL,
    action_type              TEXT NOT NULL,
    status                   TEXT NOT NULL DEFAULT 'pending'
                             CHECK (status IN (
                               'pending','approved','rejected','edited','expired','stale',
                               'submitting','submitted','succeeded','partially_succeeded',
                               'failed','cancelled'
                             )),
    proposal_json            TEXT NOT NULL,
    approved_payload_json    TEXT,
    evidence_json            TEXT NOT NULL,
    expected_state_json      TEXT,
    action_idempotency_key   TEXT NOT NULL UNIQUE,
    marketplace_task_id      TEXT,
    created_at               TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at               TEXT,
    decided_at               TEXT,
    decided_by               INTEGER REFERENCES users(id),
    decision_note            TEXT,
    submitted_at             TEXT,
    completed_at             TEXT,
    result_json              TEXT,
    error_code               TEXT,
    updated_at               TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (workspace_id, source_event_id, agent_key, recommendation_key)
);
CREATE INDEX ix_hitl_workspace_status_created
    ON hitl_queue (workspace_id, status, created_at);
CREATE INDEX ix_hitl_shop_status_expires
    ON hitl_queue (shop_id, status, expires_at);
```

proposal_json — исходная рекомендация, evidence_json — ссылки/снимок входов и quality, expected_state_json — цена/отзыв для перепроверки. Токены не хранятся. Редакция продавца сохраняется отдельно от неизменённого предложения с автором и временем. Каждый переход статуса аудируется.

HITL API адресует запись по hitl_queue.id: GET /api/admin/hitl, POST /api/admin/hitl/{id}/approve, /reject, /edit-and-approve. Черновой endpoint в ARCHITECTURE_ADMIN_AND_AGENTS.md с ключом agents/{id}/approve нужно привести к ID предложения: agent_id не должен трактоваться как ID действия.

Жизненный цикл: pending → approved/edited → submitting → submitted → succeeded/partially_succeeded; альтернативы rejected, expired, stale, failed, cancelled. Повтор с тем же idempotency key возвращает прежний результат и не создаёт второй запрос к WB.

## Pricing Agent — маржа ниже 5%

Событие относится к продаже, не заказу или возврату. Повторный sync не создаёт новую рекомендацию без новой revision.

Детерминированный слой передаёт forPay, cost, commission, logistics, advert_cost, priceWithDisc, net_profit, margin_pct; при наличии — penalty, paidStorage, deduction, currency, себестоимость на дату и текущую цену WB. Всегда передаются freshness, coverage, actual/estimated/partial, версия формулы и ссылки на источник.

commission и logistics отображаются как объяснение, но не вычитаются повторно, если уже отражены в forPay. Формулу считает Ledger, не LLM. Сейчас advert_cost распределяется от дневных затрат пропорционально выручке, это оценка, а не фактическая атрибуция по SKU.

1. Pricing calculator сравнивает кандидаты: поднять цену продавца на 5% либо предложить проверить рекламу при надёжной связи SKU→кампания.
2. +5% — кандидат, не обещание вывести маржу выше порога. Удельная маржа пересчитывается детерминированно; прогноз спроса не подразумевается.
3. Missing/устаревшая себестоимость, нулевая цена, partial finance или оценочная реклама раскрываются в карточке. Для оценочного/неполного состояния Apply блокируется до проверки либо явного подтверждения допущения человеком.
4. Без надёжной связи SKU с кампанией создаётся задача проверить рекламу вручную; система не имитирует команду отключить рекламу SKU.

JSON содержит new_price, reason, expected_margin. new_price — цена продавца в валюте магазина; expected_margin — расчётный процент удельной маржи с допущениями, не гарантия будущей прибыли.

```json
{
  "agent_key": "pricing",
  "event_id": 981,
  "action_type": "set_price",
  "sku_id": 12345678,
  "current_price": 2490.0,
  "new_price": 2615.0,
  "currency": "RUB",
  "reason": "Маржа Ledger ниже 5%; модель показывает рост удельной маржи при повышении цены продавца на 5%. Прогноз спроса не учтён.",
  "expected_margin": 7.1,
  "expected_margin_unit": "percent_per_unit",
  "data_quality": "estimated",
  "confidence": 0.68,
  "hitl_required": true
}
```

Если предложение только по рекламе: action_type=review_advertising, new_price=null, expected_margin=null, если корректный расчёт недоступен. Числа даёт deterministic calculator; LLM не придумывает цену, прибыль или эффект.

## Reputation Agent — возврат и отзыв ниже 3 звёзд

- Возврат создаёт внутреннюю карточку «Проверить возврат», показывает returnReason при наличии. Без отдельной записи отзыва публичный ответ не готовится.
- Для отзыва используются rating, текст, товар, язык и статус уже отправленного ответа. Тон выбирается из утверждённых вариантов; ответ собирается из каталога одобренных шаблонов с безопасными подстановками. Неподтверждённые обещания компенсации/исправления запрещены.
- По правилу проекта LLM не генерирует пользовательский текст. Классификация темы/тональности не меняет это ограничение; человек редактирует шаблон до публикации.
- Если отзыв не найден или статус не проверен, публикация блокируется. review_id перепроверяется перед отправкой: WB API map предупреждает, что endpoint ответа сам ID не валидирует.
- Владелец видит точный текст и нажимает «Опубликовать»; до этого WB API не вызывается.

```json
{
  "agent_key": "reputation",
  "event_id": 982,
  "trigger": "review.rating_below_threshold",
  "review_id": "review-456",
  "rating": 2,
  "action_type": "draft_review_reply",
  "tone": "empathetic",
  "template_id": "negative_quality_v1",
  "draft_reply": "Здравствуйте! Сожалеем, что товар не оправдал ожиданий. Спасибо, что сообщили о проблеме. Мы проверим информацию по товару.",
  "reason": "Оценка ниже 3 звёзд; подготовлен ответ по утверждённому шаблону.",
  "hitl_required": true,
  "data_quality": "actual"
}
```

Только возврат: action_type=inspect_return и draft_reply=null; причина берётся из источника или отображается как отсутствующая.

## HITL и проверка действия

Карточка в /admin/Feed показывает источник Ledger, товар, площадку/магазин, old→new или точный текст ответа, входы и quality/coverage/freshness, допущения и срок действия. Открытие карточки ничего не меняет.

Перед Apply сервер проверяет membership/роль и доступ к shop, статус/expiry, качество и idempotency key. Затем перечитывает цену/параметры товара или отзыв. Если expected state изменился, запись становится stale и требует нового решения. UI показывает точную операцию и перепроверяет пользовательскую редакцию.

Только server-side Action Gateway получает scoped token из защищённого хранилища. Для цены WB API map указывает POST /api/v2/upload/task (категория discountsandprices); задача асинхронная. Сохранить task ID, проверять историю/детализацию и считать успехом только подтверждённый результат товара; partial/full errors показывать явно. Для отзыва используется POST /api/v1/feedbacks/answer (категория questionsandfeedback) после повторной проверки отзыва и с последующим чтением состояния. Перед реализацией сверить актуальный контракт и лимиты в WB_API_MAP.md.

429/временные сбои повторяются по rate limit/Retry-After с тем же ключом. Повтор Apply не дублирует мутацию. Аудит хранит actor, proposal, результат и request metadata, но не token.

## Release gates и критерии Ф1.5

- **Сейчас, F1.5-prep:** схема, оба JSON-контракта, tenant mapping, migration/rollback, idempotency и статусы.
- **После G1:** подтверждены формула, возвраты, quality и сверка отчётов; проверяемые события можно включить в test mode без внешних изменений.
- **После G-demand:** ценность и повторное использование подтверждены; можно пилотировать один HITL workflow на WB.
- **После G2:** можно включать Ozon/ЯМ в event sources и HITL-потоки после их собственных проверок качества и mapping.
- **До первого price Apply:** отдельный write gate: RBAC/token scope, лимиты, stale guard, idempotency, audit, проверка async task и rollback/containment.
- Автономные правила без подтверждения на каждое действие не входят в Ф1.5; нужны отдельное решение и доказанные исходы.
- Приёмка: sync не дублирует события/предложения; workspace/shop isolation действует на чтение и исполнение; оценки не маскируются под actual; return без review не публикует ответ; успех подтверждён WB task/response; dead-letter видим и безопасно повторяем.

## Источники

- [FINANCE_AUDIT_SPEC.md](FINANCE_AUDIT_SPEC.md) — финансы, coverage, freshness и рекламная атрибуция.
- [ARCHITECTURE_ADMIN_AND_AGENTS.md](ARCHITECTURE_ADMIN_AND_AGENTS.md), [AGENTS_SYSTEM_PROMPTS.md](AGENTS_SYSTEM_PROMPTS.md) — общая агентная модель; эта спецификация уточняет Ledger MVP.
- [WB_API_MAP.md](WB_API_MAP.md) — методы цен/скидок и отзывов; контракт/лимиты сверяются перед реализацией.
