# Юнит-экономика: мастер-товары, формулы и фабрика калькуляторов

Документ описывает, как в HermesOS устроен расчёт юнит-экономики для трёх
площадок (WB, Ozon, ЯМ): где хранится себестоимость, как один физический товар
живёт тремя карточками, по каким формулам считается выплата и как данные
доходят от ввода себестоимости до контроля маржи.

Все формулы и числа в примерах получены запуском кода на 17.10.2026,
источник — файлы, указанные в каждом разделе.

## Карта слоёв

| Слой | Файлы | Отвечает за |
|---|---|---|
| Хранение | `crm_app/db.py` | `shops`, `products`, `skus`, `master_products`, `cost_history` |
| Группировка | `crm_app/services/product_grouper.py` | мастер-товар и привязка карточек |
| API мастеров | `crm_app/api/master_products.py` | список, объединение, себестоимость мастера |
| API модулей | `crm_app/api/modules.py` | unit-econ, margin-control, PATCH себестоимости SKU |
| Формула WB | `wizards/core/kvv_spp.py` | выплата AH, кВВ по категории и модели |
| Площадочные адаптеры P&L | `wizards/marketplaces/` | `calc_payout`, комиссия, логистика, эквайринг |
| Тарифные адаптеры | `wizards/core/tariff_adapters/` | обработка, логистика, хранение, приёмка |
| Фабрики | `wizards/marketplaces/registry.py`, `wizards/core/tariffs.py` | выбор адаптера по коду площадки |
| Советы | `wizards/core/margin_control.py` | зоны, heatmap, целевая маржа |

## 1. MasterProduct vs Listing

### Три уровня товара

```
MasterProduct (master_products)      ← один физический товар, своя себестоимость
  master_sku = "MIL-DRESS-01"          одна на все площадки
  cost_json  = {"purchase_price": 500, "logistics": 100, "cost": 600}
        │
        ├── Product (products)  shop_id → shops(wb)      external_id = nmId 334820823
        ├── Product (products)  shop_id → shops(ozon)    external_id = product_id 123456
        └── Product (products)  shop_id → shops(yam)     external_id = offerId "MIL-DRESS-01"
                 │
                 └── Sku (skus)  sku_id = barcode размера (несколько на карточку)
```

- `MasterProduct` — **товар селлера**. Ключ `(user_id, master_sku)`,
  constraint `uq_master_user_sku`. Поля: `id`, `user_id`, `name`,
  `master_sku`, `cost_json`, `created_at`.
- `Product` — **карточка площадки (листинг)**. Ключ `(shop_id, external_id)`.
  Поля: `id`, `shop_id`, `external_id`, `master_id`, `name`, `brand`,
  `category`, `current_price`, `cost_json`, `stock`.
- `Sku` — размер/баркод внутри карточки. `skus.sku_id` — barcode,
  `skus.product_id` → `Product.id`.

Разделение простое: **себестоимость — на мастере, цена и остаток — на карточке**.
Закупка и логистика у одной и той же вещи на WB и Ozon одинаковые, а цена,
скидка и комиссия — разные. Поэтому `cost_json` есть и у мастера, и у карточки:
мастер — источник правды, карточка — денормализованная копия, чтобы расчёты
не джойнили лишний раз.

`Product.master_id` — `NULL` до группировки. Это нормальное состояние: карточки
попадают в базу из синка по одной, объединение делает клиент или онбординг.

### Как группируются карточки

`crm_app/services/product_grouper.py` не коммитит сессию — фиксирует вызывающий.

| Функция | Что делает |
|---|---|
| `find_or_create_master(db, user_id, name, master_sku)` | находит мастера по артикулу или создаёт. Гонка двух запросов разрешается через `begin_nested()` (SAVEPOINT): проигравший `IntegrityError` перечитывает созданную строку |
| `link_listing_to_master(db, product_id, master_id)` | проверяет владельца и ставит `product.master_id` |

Владелец карточки проверяется через `shops.user_id == f"user_{master.user_id}"`
(конвенция `owner_key`, а не int-PK). Чужой мастер или чужой товар — `ValueError`,
а не тихая перезапись.

HTTP-обёртка — `crm_app/api/master_products.py`, тариф Basic+ (фича `margin_control`):

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/api/modules/master-products` | мастера + их карточки по площадкам |
| GET | `/api/modules/master-products/unlinked-cards` | карточки без мастера (выбор для модалки «Объединить») |
| POST | `/api/modules/master-products/link` | объединить выбранные карточки |
| PATCH | `/api/modules/master-products/{master_id}/cost` | себестоимость мастера + раскладка по карточкам |

`POST /link`: тело `{"product_ids": [1,2], "master_sku": "...", "name": "..."}`.
Если одна из карточек уже привязана — используется её мастер (merge «в
существующий», берётся `min(existing_ids)`), иначе создаётся новый с
`master_sku` из тела или `MP-{external_id}` первой карточки. Дубли в
`product_ids` → 400, чужие карточки → 403 **до** записи (иначе остался бы
мастер с половиной привязок), отсутствующие → 404.

Ответ `POST /link`:

```json
{"id": 7, "name": "Платье MILANDR", "master_sku": "MIL-DRESS-01", "linked_product_ids": [1, 2]}
```

`PATCH /{master_id}/cost` пишет `master_products.cost_json` и **раскладывает ту
же себестоимость по всем привязанным карточкам** (`products.cost_json`), добавляя
по строке в `cost_history` на каждую карточку. Без раскладки новая
себестоимость не доехала бы до расчётов: margin-control читает только
`products.cost_json`.

```json
{
  "master_id": 7,
  "master_sku": "MIL-DRESS-01",
  "old_cost": 0.0,
  "new_cost": 600.0,
  "cost_json": "{\"purchase_price\": 500.0, \"logistics\": 100.0, \"cost\": 600.0}",
  "linked_product_ids": [1, 2],
  "changed_at": "2026-10-17T06:20:00+00:00",
  "reason": "закупка по новой партии"
}
```

Контракт `cost_json` — тот же, что у `PATCH /api/modules/sku/{sku_id}/cost`
(см. `docs/MODULES_API.md`): статьи `purchase_price`, `logistics`, `packaging`,
`customs`, `labor`, `overhead`, `materials` суммируются в `cost`; `defect_pct`
пишется отдельно и в сумму не входит. Старая себестоимость читается **до**
перезаписи, иначе история показала бы «было = стало».

## 2. Формулы WB / Ozon / ЯМ

### 2.1 Что считает клиентский модуль (margin-control, unit-econ)

`crm_app/api/modules.py::_unit_econ` — общий контур для всех площадок. Он
считает от цены карточки и себестоимости, а площадочная специфика приходит в
полях карточки (`commission`/`kvv`, `spp`, `drr`, `seller_discount`).

```
buyer_price = price × (1 − seller_discount/100)
kvv_pct     = commission > 0 ? max(commission, 1) : 0
payout      = buyer_price × (1 − kvv_pct/100) − buyer_price × 0.023
drr_rub     = buyer_price × drr/100
spp_rub     = buyer_price × spp/100
profit      = payout − cost − drr_rub − spp_rub
margin_pct  = profit / buyer_price × 100
breakeven   = cost / (1 − kvv_pct/100 − 0.023 − drr/100 − spp/100)
```

Зоны маржи: `green` ≥ 20%, `yellow` ≥ 10%, иначе `red`.
Эквайринг `0.023` — константа `_ACQUIRING` (`modules.py:50`).

Пример (проверен запуском `_unit_econ`): цена 2990, скидка 10%, себестоимость
650, кВВ 25%, ДРР 5%, СПП 0.

```
buyer_price = 2990 × 0.9           = 2691.00
payout      = 2691 × 0.75 − 2691×0.023 = 2018.25 − 61.89 = 1956.36
drr_rub     = 134.55
profit      = 1956.36 − 650 − 134.55 = 1171.81
margin_pct  = 43.55%      → зона green
breakeven   = 650 / (1 − 0.25 − 0.023 − 0.05) = 960.12
```

Если `cost <= 0` — расчёт **не выполняется**: `400` + заголовок
`X-Needs-Cost: true`, карточка уходит в `needs_cost` ответа margin-control.
Считать маржу по нулевой себестоимости нельзя: получилась бы завышенная
прибыль, то есть враньё клиенту.

### 2.2 WB — формула v3 (`wizards/core/kvv_spp.py`)

Верифицирована на 298/298 строках отчёта, максимальное отклонение AH 0.0098 ₽.
Источник канона: `.session/reference/V3_FORMULA_2026-10-06.md`.

```
X  = max(base_kvv, 1.0)                  # Min кВВ = 1%
AC = T × 0.023                           # эквайринг (доля, не процент)
AH = T × (1 − X/100) − AC                # выплата продавцу
AA = T × (X − W) / (100 × 1.22)          # удержание комиссии (в AA есть /1.22)
Y  = X / 1.22 ,  Z = Y − W               # для отчётных полей
```

Ключевые правила формулы: СПП (`W`) **не входит** в AH (п. 5.4 оферты);
`level_discount` отдельно не вычитается (уже внутри `X`); деление на 1.22
только в `Y`/`AA`, но не в AH.

`base_kvv` берётся `get_base_kvv(category, sales_model)` по приоритету:
1) кэш живых ставок WB API (`wb_tariffs_commission.json`,subjectID),
2) статический `tools/data/kvv_by_category.json` (fallback),
3) дефолт 25%.

Модели продаж маппятся на поля API: `fbw → paid_storage`, `fbs → fbs_marketplace`,
`dbs → dbs`, `edbs → edbs`, `c_and_c → pickup`, `booking → booking`.

Пример (живые данные, `get_base_kvv("Домкраты","fbs")` → 40.0%, `source:
api:common-api (subjectID=770)`), T = 2990 × 0.9 = 2691:

```
AH = 2691 × (1 − 40/100) − 2691 × 0.023 = 1614.60 − 61.89 = 1552.71 ₽
```

При fallback-ставке 25% (та же T): `2691 × 0.75 − 61.89 = 1956.36 ₽`.
Разница 404 ₽ на единицу — поэтому ставку нельзя «прикидывать»: 25% это дефолт
для неизвестной категории, а не средняя.

### 2.3 Ozon (`wizards/marketplaces/ozon/adapter.py`)

```
commission = T × commission_pct/100            # fbo 13%, fbs 15%, realfbs 18%
logistics  = T × 5.0/100
acquiring  = T × 1.5/100
payout     = T − commission − logistics − acquiring
```

Ставки — оценка (`source: "estimate"`, `confidence: "low"`, в коде `TODO:
сверить с офертой Ozon`), категория не используется: комиссия зависит только
от модели продаж.

Пример (T = 2691, FBS, проверено запуском):

```
commission = 403.65    logistics = 134.55    acquiring = 40.37
payout     = 2691 − 403.65 − 134.55 − 40.37 = 2112.43 ₽
```

Ответ адаптера: `{"payout_rub": 2112.43, "breakdown": {...}, "commission_pct":
15.0, "logistics_pct": 5.0, "acquiring_pct": 1.5, "sales_model": "FBS"}`.

Контракт адаптеров (зафиксирован в `wizards/marketplaces/base.py` и тестами
`tests/test_payout_contract.py`):

- выплата — **всегда** `payout_rub` (float, ₽); ключ `value` в адаптерах не
  используется (он остался только у канона `kvv_spp.calc_payout`);
- `get_acquiring_pct()` — **всегда доля** (0.023 = 2,3%), без процентов;
  в ответе `calc_payout` поле `acquiring_pct` — проценты (1.5 = 1,5%),
  потому что так его читает человек и UI.

### 2.4 Я.Маркет (`wizards/marketplaces/yandex_market/adapter.py`)

```
X  = commission_pct                            # из POST /tariffs/calculate
AC = T × 0.015                                 # get_acquiring_pct()
AH = T × (1 − X/100) − AC
```

Комиссия запрашивается у API с кэшем 24 ч; при `KeyError`/`ValueError`/
`RuntimeError` отдаётся fallback 15% с `confidence: "placeholder"`. Формат
ответа `/tariffs/calculate` в коде помечен `TODO: требует верификации`.

Пример (T = 2691, X = 15%): `AH = 2691 × 0.85 − 40.37 = 2287.35 − 40.37 =
2246.98 ₽`. Ответ адаптера — `payout_rub: 2246.98` (плюс `formula`,
`commission_pct`, `acquiring_pct` в процентах).

### 2.5 Тарифные адаптеры (обработка, логистика, хранение, приёмка)

Отдельный слой `wizards/core/tariff_adapters/` отвечает не за выплату, а за
издержки фулфилмента. `calc_full_economics(...)` суммирует три статьи:

```
total_cost = processing_cost + logistics_cost + storage_cost
```

| Площадка | Хранение (fallback) | Логистика | Курс |
|---|---|---|---|
| WB | 0.08 ₽/л/сутки (`WB_STORAGE_PER_LITER_PER_DAY`) | тариф × КТР × qty (короб) / тариф × паллеты; API `/tariffs/box`, `/tariffs/pallet`, fallback — константы оферты | СЦ/ПФЦ/ППТ/ПВЗ × FBW/FBS/DBS |
| Ozon | 0.06 ₽/л/сутки | базовый тариф × объёмный вес × qty, где вес = `max(физический, volume_l/5)` | FBO/FBS/realFBS |
| ЯМ | 0.07 ₽/л/сутки | `YM_LOGISTICS_BASE_RATE` 30 ₽/отправление × qty, поверх — API тарифных зон | FBY/FBS/DBS |

Пример (10 шт., 1 л, 30 дней, схема FBW, проверено запуском
`calc_full_economics`):

| Площадка | processing | logistics | storage | total |
|---|---|---|---|---|
| WB | 0 | 0 | 2.40 | **2.40 ₽** |
| Ozon | 0 | 0 | 1.80 | **1.80 ₽** |
| ЯМ | 0 | 300.00 | 2.10 | **302.10 ₽** |

Хранение считается как `ставка × объём × дни` — количество штук в него не
входит; логистика ЯМ умножается на `qty`.

Оговорка к таблице: кэши `data/tariffs/ozon/{commission,logistics}.json` и
`data/tariffs/yandex_market/{commission,logistics}.json` содержат
`{"ok": true, "data": "mock"}`. Адаптер видит `ok: True` и возвращает заглушку
вместо фоллбэка на константы оферты — поэтому у Ozon логистика в примере `0`,
а у ЯМ считаются только константы (`300` + хранение). Живые ставки есть только
у WB (`data/tariffs/wildberries/commission.json` — реальный отчёт API).

## 3. Factory Pattern

Фабрик две, потому что задачи разные: одна считает **сколько заплатит
площадка**, другая — **сколько стоит фулфилмент**.

### 3.1 Фабрика P&L: `wizards/marketplaces/registry.py`

```python
_MARKETPLACES = {"wildberries": WildberriesAdapter,
                 "ozon": OzonAdapter,
                 "yandex_market": YandexMarketAdapter}
get_adapter(name)      # → экземпляр адаптера, ValueError на неизвестный код
list_marketplaces()    # → ["wildberries", "ozon", "yandex_market"]
```

Интерфейс `MarketplaceAdapter` (`wizards/marketplaces/base.py`): `name`,
`sales_models`, `get_commission`, `get_logistics_cost`, `get_acquiring_pct`,
`calc_payout`, `detect_sales_model`, `normalize_sales_report`, `fetch_card`.

Контракт ответа `calc_payout` — единый ключ `payout_rub`; ставка эквайринга
`get_acquiring_pct()` — доля (0.023 = 2,3%), не проценты.

Потребитель — `wizards/core/multi_marketplace.py::compare_pnl(...)`: гоняет
все площадки, собирает `payout / commission / logistics / acquiring` и отдаёт
`best_payout`, `savings_if_switch`, `errors`. Ошибка одной площадки не роняет
отчёт: она попадает в `errors`, остальные считаются (`strict=True` пробрасывает
исключение).

### 3.2 Фабрика тарифов: `wizards/core/tariffs.py`

```python
_TARIFF_ADAPTERS = {"wildberries": ..., "wb": ...,      # алиасы допустимы
                    "ozon": ...,
                    "yandex_market": ..., "ym": ...}
get_tariff(marketplace)   # → MarketplaceTariffs
```

Интерфейс `MarketplaceTariffs` (`wizards/core/tariff_adapters/base.py`):
`calc_processing`, `calc_logistics`, `calc_storage`, `fetch_commission`,
`fetch_acceptance_coefficients`. Все деньги — `Decimal`, не `float`.

Потребители: `calc_full_economics`, `compare_processing`, `compare_schemes`,
`compare_marketplaces`, `compare_ozon_vs_wb`, `estimate_storage_cost_smart`.

### 3.3 Чем фабрики отличаются

| | `marketplaces/registry.py` | `core/tariffs.py` |
|---|---|---|
| Вопрос | сколько заплатит площадка | сколько стоит фулфилмент |
| Единица | ₽ выплаты на единицу | ₽ издержек на партию |
| Ключи | строго 3 кода | 3 кода + алиасы `wb`, `ym` |
| Числа | `float` | `Decimal` |
| Кэш | `data/tariffs/{mp}/*.json`, TTL 24 ч | там же |
| Источник ставок | WB — живой API, Ozon/ЯМ — заглушки (см. §5) | WB — живой API, Ozon/ЯМ — заглушки |

### 3.4 Как добавить площадку

1. Адаптер P&L: наследник `MarketplaceAdapter`, реализовать все методы из
   §3.1 (`calc_payout`, `get_commission`, `get_logistics_cost`,
   `get_acquiring_pct`, `detect_sales_model`, `normalize_sales_report`,
   `fetch_card`, `name`, `sales_models`); зарегистрировать в `_MARKETPLACES`.
2. Адаптер тарифов: наследник `MarketplaceTariffs`, пять методов; зарегистрировать
   в `_TARIFF_ADAPTERS` (и алиас короткого кода).
3. `shops.marketplace` — код площадки (сейчас `wb`, `ozon`, `yam`), он же
   код в `_MARKETPLACE_LABELS` (`api/master_products.py`) — иначе в UI
   покажется `code.upper()`, а не подпись («ЯМ», «Ozon»).
4. Ветка в `_load_cards` (`api/modules.py`): как забирать карточки площадки.
5. Тесты: `tests/test_tariffs.py`, `tests/test_tariffs_ozon_yam.py`,
   `tests/test_s01_tariffs_integration.py`, `tests/test_multi_marketplace.py`.

## 4. Поток данных: ввод себестоимости → Margin Control

```
клиент вводит статьи себестоимости
        │
        ├── (A) PATCH /api/modules/sku/{sku_id}/cost     — по карточке
        │      _resolve_product_from_sku → CostUpdateRequest
        │      → _build_cost_json → products.cost_json
        │      → CostHistory(sku_id=products.id, old/new, changed_by, reason)
        │
        └── (B) PATCH /api/modules/master-products/{master_id}/cost — по мастеру
               _build_cost_json → master_products.cost_json
               → для каждой Product с master_id: products.cost_json = тот же JSON
               → CostHistory на каждую карточку
        │
        ▼
GET /api/modules/margin-control
        │  _load_cards(db, user_id)            X-Ray каждой площадки → карточки
        │  _attach_db_costs(db, cards, user_id) products.cost_json → card.cost
        ▼
   для каждой карточки
        │  _card_needs_cost(card)?
        │    ├── да  → needs_cost[]  (маржа не считается)
        │    └── нет → _unit_econ(card)
        │                price <= 0 → cards_skipped
        │                cost  <= 0 → 400 «нет себестоимости»
        │                иначе payout/profit/margin/breakeven/zone
        ▼
   сводка: avg_margin_percent, zones{green,yellow,red}, cards[],
           cards_needs_cost, needs_cost[], cards_skipped,
           recommendation (recommend_target_margin),
           heatmap (scenario_heatmap), recommendations (РРЦ-советы)
```

### Пошагово

1. **Ввод.** Тело валидируется `CostUpdateRequest`: нужен либо `cost`, либо
   хотя бы одна из семи рублёвых статей; отрицательные значения и `cost: 0`
   отсекает схема (422). Итог собирает `_build_cost_json`: если статьи есть —
   сумма статей (присланный `cost` игнорируется), иначе берётся `cost`.
2. **Запись.** `products.cost_json` (строка JSON) + строка в `cost_history`.
   Для мастера — ещё и раскладка по всем привязанным карточкам, чтобы расчёты
   по каждой площадке увидели новую себестоимость.
3. **Сбор карточек.** `_load_cards` идёт по магазинам пользователя
   (`services`), зовёт X-Ray соответствующей площадки (`xray.py`,
   `xray_ozon.py`, `xray_yam.py`). Упавший магазин не ломает ответ, пока жив
   хотя бы один; 503 — только если не ответил ни один. Каждой карточке
   проставляются `marketplace` и `shop_uid` (`_tag_shop`) — по ним UI рисует
   бейдж площадки и понимает, из какого кабинета карточка.
4. **Подмешивание себестоимости.** `_attach_db_costs` выбирает
   `Product.external_id → cost_json` и кладёт `card_cost(...)` в атрибут
   `cost` карточки. Карточки, которых нет в `products` (не синхронизированы),
   остаются без себестоимости — они честно попадут в `needs_cost`.
5. **Решение «считать или нет».** `_card_needs_cost` возвращает `True`, если
   нет ни явного `cost`/`cost_price > 0`, ни положительного `card_cost`.
6. **Расчёт.** `_unit_econ`: выплата → ДРР/СПП → прибыль → маржа →
   безубыточность → зона. Отсутствие цены у отдельной карточки — `skip`, а не
   падение модуля; отсутствие цены у всех — 400.
7. **Сводка.** Средняя маржа считается **только по посчитанным** карточкам.
   `recommendation` и `heatmap` строятся по первой посчитанной карточке через
   `wizards/core/margin_control.py`; при пустом магазине они `{}`.
8. **Сервисные метрики.** `avg_margin_percent`, `zones`, `cards_needs_cost`
   питают дашборд и «Контроль маржи» в портале
   (`portal/app/(app)/modules/margin-control/page.tsx`), `needs_cost`
   подсвечивает карточки, которые клиент ещё не заполнил.

### Где что лежит

| Данные | Таблица / поле | Кто пишет | Кто читает |
|---|---|---|---|
| себестоимость мастера | `master_products.cost_json` | `PATCH /api/modules/master-products/{id}/cost` | list_master_products, раскладка |
| себестоимость карточки | `products.cost_json` | `PATCH /api/modules/sku/{sku}/cost`, раскладка мастера | `_attach_db_costs`, `_card_needs_cost` |
| история правок | `cost_history` | оба PATCH | `GET /api/modules/sku/{sku_id}/cost/history` |
| цена карточки | `products.current_price`, X-Ray | синк цен / X-Ray | `_unit_econ` |
| баркод размера | `skus.sku_id` | синк | `_resolve_product_from_sku` |
| код площадки | `shops.marketplace` (`wb`/`ozon`/`yam`) | онбординг | `_load_cards`, `_marketplace_label` |

## 5. Известные расхождения (проверены запуском)

Это не «как задумано», а как реально работает код на 17.10.2026. Менять
поведение API без решения владельца продукта нельзя — при правке обновить
и этот раздел.

Сначала — два дефекта, которые были найдены аудитом и **исправлены**
(коммит `fix(calc): unify payout keys and acquiring units across marketplaces`,
тесты `tests/test_payout_contract.py`):

1. ~~**Ozon: `payout_rub` вместо `value`.**~~ Исправлено: все адаптеры отдают
   `payout_rub`, `compare_pnl` читает только его. Было — выплата Ozon в отчёте
   `0.0` и `best_payout` всегда WB; стало — `2112.43 ₽` и `best_payout: ozon`.
2. ~~**Единицы эквайринга не согласованы.**~~ Исправлено: `get_acquiring_pct()`
   везде доля, Ozon отдаёт `0.015` вместо `1.5`. Было — `2691 × 1.5 = 4036.5 ₽`;
   стало — `2691 × 0.015 = 40.37 ₽`.

Остальные расхождения (не исправлены):

3. **ЯМ и Ozon: `requests` и необработанный 401.** Оба адаптера ходят в API
   через `requests` (`ozon/adapter.py`, `yandex_market/adapter.py`), хотя стек
   проекта — `httpx`. У ЯМ `get_commission` ловит только
   `KeyError/ValueError/RuntimeError`: `HTTPError` уходит наружу, поэтому без
   рабочего `YANDEX_MARKET_API_KEY` fallback 15% не срабатывает и вызов падает
   `401`. Проверено: `compare_pnl` вернул `yandex_market: {"error": true}`.
4. **Ozon/ЯМ комиссии — заглушки.** `data/tariffs/ozon/commission.json` и
   `data/tariffs/yandex_market/commission.json` содержат `{"ok": true, "data":
   "mock"}`; `calc_full_economics` для них возвращает `commission.source:
   "cache"` с этой заглушкой. Живые ставки есть только у WB.
5. **Тесты тарифных адаптеров красные из-за mock-кэша.** Прогон
   `pytest tests/test_tariffs.py tests/test_tariffs_ozon_yam.py
   tests/test_multi_marketplace.py` (с `PYTHONPATH=/root/mp-manager`) даёт
   **25 failed, 145 passed, 1 skipped**: тесты ждут `logistics_cost`/`Decimal`,
   а адаптер отдаёт `{"source": "cache", "data": "mock"}` из
   `data/tariffs/ozon/logistics.json`. То есть тесты правы, данные в кэше — нет.
6. **`savings_if_switch` учитывает площадки с ошибкой.** `_calc_savings`
   считает `best − среднее(остальных)`, а у площадки с ошибкой `payout = 0`,
   из-за чего «экономия» завышена: на живом прогоне `best = ozon 2112.43`,
   `wildberries 1552.71`, `yandex_market error` → `savings_if_switch = 1336.07`
   (среднее посчитано с нулём ЯМ). Корректно — игнорировать площадки с
   `error: true` или сравнивать только с рабочими.
7. **margin-control считает по WB-центричной формуле.** `_unit_econ` берёт
   `kvv` из карточки, а при его отсутствии `kvv_pct = 0`; эквайринг жёстко
   `0.023`; формулы комиссий Ozon (13/15/18%) и ЯМ (API) в этот путь не
   подмешиваются. Для Ozon/ЯМ карточек «сырая» маржа в margin-control — оценка
   до появления площадочных адаптеров в этом контуре.

## Ссылки

- `docs/MODULES_API.md` — контракты `PATCH /api/modules/sku/{sku_id}/cost`,
  `GET .../cost/history`, `GET /api/modules/margin-control`, флаги `needs_cost`.
- `.session/reference/V3_FORMULA_2026-10-06.md` — канон формулы WB v3.
- `tools/data/kvv_by_category.json` — fallback-ставки кВВ.
