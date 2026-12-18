# Owner Decision Record — Free/Basic для трёх маркетплейсов
**Decision ID:** OD-PRODUCT-TRI-MP-01 | **Дата:** 2026-11-28 | **Статус:** OWNER-APPROVED (прямое сообщение владельца)

## Решение
1. Free и Basic launch должны поддерживать Wildberries, Ozon и Яндекс Маркет. Не ограничивать продукт первым маркетплейсом и не переносить остальные площадки в позднюю фазу.
2. Общая продуктовая последовательность для трёх платформ: подключение → достоверная синхронизация → Data Trust/coverage → себестоимость → первый финансовый insight → полный Unit Economics/Finance Audit на Basic → margin-control и сценарии → рекомендации.
3. Общая модель там, где семантика совместима; marketplace-specific source mapping, формулы, ограничения и provenance остаются отдельными.
4. Free: 1 магазин/workspace на любой из трёх площадок; 10 SKU; 10 AI calls/workspace/month, reset 1-го числа. Данные сохраняются при достижении лимитов; ограниченные операции блокируются.
5. Basic: до 3 магазинов; 100 SKU/workspace; 2 900 ₽/month; 100 AI calls/workspace/month, reset в дату продления. Сценарий 1 WB + 1 Ozon + 1 Yandex Market должен быть доступен при отсутствии marketplace-specific ограничений.
6. Free: подключение, базовый обзор, упрощённый SKU economics/first trusted insight. Basic: полный Unit Economics, financial breakdown, finance audit/coverage, margin guardrails, price/discount scenarios и продвинутые insights. Marketplace write actions не входят в launch scope.
7. Сохраняются finance-first приоритеты, provenance, actual/estimated distinction, товары/заказы/остатки, аналитика/рекомендации и controlled automation. Изменяется marketplace launch dependency: parity Free/Basic across all 3 platforms — release requirement.
8. Обязательное reuse-first правило: не повторять API clients, adapters, connectors, normalized orders, calculators, tariff adapters, onboarding, audit UI/API, UX/specs и тесты без fresh inventory. Перед каждой сессией и каждым существенным task перепроверять контекст, Owner Decisions, branch/HEAD/remotes/status/worktrees, текущие файлы, WIP, тесты и evidence; классифицировать REUSE/VERIFY/REPAIR/EXTEND/NEW и обосновывать NEW. Сохранять WIP; патчить canonical files, не плодить shadow docs. Протокол: docs/REUSE_FIRST_RECONCILIATION_PROTOCOL.md.

## Context and governance
OWNER-REPORTED: владелец сообщает о перераспределении рынка после недавних событий вокруг WB. Это стратегический context, не независимое market research.
Presence of connector/adapter/API test/page is not proof of marketplace E2E, financial accuracy or production readiness.
Decision does not promote Security, Finance, Quota, E2E or Release gates. Production release/deploy/migration/runtime activation/marketplace writes require separate authorization.

## Tariffs
| | Free | Basic |
|---|---|---|
| Marketplace | WB/Ozon/Yandex Market (choose one shop) | WB/Ozon/Yandex Market; 3 shops can coexist |
| Shops/workspace | 1 | 3 |
| SKU/workspace | 10 | 100 |
| AI calls/workspace | 10/month | 100/month |
| Reset | 1st of month | renewal date |
| Financial value | simplified economics + first trusted insight | full SKU Unit Economics + finance coverage/audit |
| Write actions | disabled | disabled initially |

Billing lifecycle stays as already approved: grace 3 days / 3 payment attempts; upgrade immediate with prorated payment; downgrade next period; auto-renewal cancellation does not terminate paid access. Providers: YooMoney and T-Bank; Sberbank future. These are decisions, not implementation evidence.

## Cross-marketplace release acceptance
Each platform must independently pass: connect/credentials/scopes; catalog and stable SKU identity; orders/sales/finance sync; freshness/coverage/partial/error states; source provenance; cost input/history; deterministic economics; expense mapping; returns/reversals/corrections; reconciliation; Free first-value; Basic full economics/audit/margin scenarios; quota/paywall/upgrade/data-preservation; tenant isolation, RBAC, token-safe logging, audit, rate limits, fail-closed; hermetic contract/integration/E2E per platform and combined 3-shop workspace; independent finance/security review and release gates.

This dated decision overrides the old product-scope restriction “WB first, Ozon after WB, Yandex not promised” for Free/Basic launch. Historical docs remain unchanged and are reconciled by this record.

## Current original-WIP reconciliation (read-only)
The original dirty worktree has extensive finance remediation artifacts; no duplicate finance implementation was started. The existing dated Financial Acceptance Decision Pack reports eight proposed owner decisions and zero approved at its snapshot. The current general product implementation instruction does not implicitly approve those finance-specific decisions or money-path changes. Before TRI-FIN-01 code, reconcile current WIP reports and obtain/confirm the required owner decision, then independent finance review.
