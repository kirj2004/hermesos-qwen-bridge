# Ozon и Яндекс Маркет — финансовая логика (спецификация)

Дата: 2026-10-19
Статус: проектная спецификация. Код не менялся. Формулы WB (КВВ) не менялись.
Связано: [G2_OZON_YAM_SPEC.md](G2_OZON_YAM_SPEC.md), [FINANCE_AUDIT_SPEC.md](FINANCE_AUDIT_SPEC.md), [WB_API_MAP.md](WB_API_MAP.md).

Ограничение проверки: официальные OpenAPI-схемы Ozon и ЯМ в этой сессии не загружались. Все имена методов и полей, не подтверждённые в G2 или в коде репозитория, помечены как **кандидат** и проверяются фикстурами до реализации.

---

## 1. Главный вывод

1. У Ozon и ЯМ **нет `forPay`**. Прибыль нельзя считать по WB-формуле `net_profit = forPay - cost - penalty - paidStorage - deduction - allocated_advert`.
2. Для Ozon и ЯМ источник правды по деньгам — **финансовые операции/отчёты площадки**. Строка заказа даёт только цену и количество.
3. Расчёт прибыли для этих площадок: `mp_net_v1` (см. §4). Версия формулы записывается в каждую строку.
4. Любая сумма без источника — `NULL`, не `0`. Оценка по тарифу — отдельное поле с `quality_status = estimated`.

### Что уже не так в текущем коде (только факты)

| Место | Что происходит | Последствие |
|---|---|---|
| `crm_app/api/modules.py:1946-1951` | Цикл продаж в `live-sales` применяет WB-логику ко всем строкам `marketplace_orders` без ветки по площадке. `commission` считается из `discountPercent` и `spp`, `acquiring` — фиксированные 2.13%. | Для строки Ozon/ЯМ поля `discountPercent`/`spp` отсутствуют → `commission = 0` (тихий ноль). Эквайринг 2.13% — ставка WB, к Ozon/ЯМ не относится. |
| `crm_app/api/modules.py:1954-1956` | `delivery = None`, если нет `forPay`. | Прибыль → `None`; это верно, но `commissionPercent` в ответе (`modules.py:2060`) всё равно возвращается как `0`. |
| `crm_app/api/modules.py:1960` | `cost = 0.0`, когда себестоимость не найдена. | Нужен `cost = NULL` и отдельный статус, иначе выглядит как нулевая себестоимость. |
| `crm_app/api/modules.py:1800` | Финансовая выборка `WbFinanceReport` фильтруется `marketplace == "wb"`. | Для Ozon/ЯМ финансовой детализации в `live-sales` нет вообще. |
| `crm_app/api/modules.py:1982` | Ключ сопоставления `(srid, nm_id)` — WB-ключ. | У Ozon/ЯМ `nm_id` пуст, ключ не сработает корректно. |
| `tools/ozon_api.py:304` | Финансы через `POST /v1/finance/transaction/list`. | G2 требует проверить переход на v3 (`/v3/finance/transaction/list`). Helper — не спецификация. |
| `tools/ozon_api.py:391-398` | `_normalize_finance` сохраняет только `transaction_id, amount, type, date`. | Теряются `operation_id`-подобные поля, posting number, список услуг (`services`) — без них нет разбивки комиссии и логистики. |
| `tools/ozon_api.py:372-381` | `_normalize_order` не содержит `commission`, `payout`, `financial_data`. | Строка заказа Ozon не несёт финансовых полей. |
| `tools/yam_api.py:273-296` | `_normalize_yam_order`: `price` = `itemsTotal`, `record_type` = `"order"` (жёстко). | Нет `transactionId`, `paymentStatus`, отчётов; возвраты и выплаты не разбираются. |

**Охват данных.** В `marketplace_orders` сейчас 396 строк, все `wb`. Строк Ozon и ЯМ нет. Ошибка в fallback — латентная: проявится при первой синхронизации Ozon/ЯМ. Это надо учесть до включения синхронизации.

---

## 2. Источники данных

### 2.1. Ozon (Seller API, host `https://api-seller.ozon.ru`)

| Назначение | Метод | Статус | Что берём |
|---|---|---|---|
| Отправления FBS | `POST /v3/posting/fbs/list` | Из G2 (проверить схему) | `posting_number`, `status`, `products[]` (`sku`, `offer_id`, `price`, `quantity`), `financial_data.products[]` (`commission_amount`, `commission_percent`, `payout`) — если поле присутствует в схеме модели |
| Отправления FBO | FBO-метод по текущей схеме | Из G2 (метод не назван точно) | Аналогично FBS |
| Финансовые операции | `POST /v3/finance/transaction/list` | Из G2 (проверить схему) | Построчные операции: тип, дата, сумма, `posting_number`, список услуг. Пагинация последовательная |
| Возвраты FBS | метод возвратов FBS | **кандидат, не подтверждён** | Статус возврата, `posting_number`, сумма |
| Возвраты FBO | метод возвратов FBO | **кандидат, не подтверждён** | То же |

Замечание: `tools/ozon_api.py` использует `/v1/finance/transaction/list`. Перед реализацией зафиксировать OpenAPI-схему v3 и контрольный ответ для каждой модели (FBS, FBO, realFBS).

### 2.2. Яндекс Маркет (Partner API)

| Назначение | Метод / отчёт | Что берём |
|---|---|---|
| Заказы (оперативно) | `POST /v2/campaigns/{campaignId}/stats/orders` | `orderId`, `partnerOrderId`, `shopSku`, `marketSku`, `price`, `count`, `orderDeliveryDate`, `status`, скидки |
| Реализация | отчёт «Реализация» (`generateGoodsRealizationReport`) | Строки реализации: цена, количество, дата |
| Платежи | отчёт «Платежи» (`generateUnitedNettingReport`) | `transactionId`, `transactionDate`, `transactionSum`, `transactionType`, `paymentStatus`, `orderId` |
| Стоимость услуг | отчёт «Стоимость услуг» (`generateUnitedMarketplaceServicesReport`) | `serviceName`, `serviceDateTime`, `orderId` (если есть), сумма услуги |
| Невыкупы и возвраты | отчёт «Невыкупы и возвраты» (`generateUnitedReturnsReport`) | `returnNumber`, `returnReason`, `orderId`, суммы возврата |
| Статус отчёта | `GET /v2/reports/info/{reportId}` | Отчёты асинхронные: сохранить `reportId`, опрашивать, скачать, сохранить строки сразу |

Из G2: `serviceName` — название услуги, `deliveryService` — название службы доставки, **не сумма**. Временная download-ссылка отчёта не постоянна.

---

## 3. Модель строки и компоненты

### 3.1. Разделение фактов

- **Строка продажи** (`record_type = sale`): товар, количество, цена покупателя/площадки. Денежного потока не несёт.
- **Компоненты** (`financial_components`): операции площадки с `signed_amount` (кредит продавцу `+`, удержание `-`). Комиссия, логистика, услуги, возврат, компенсация — отдельные компоненты.
- **Выплата** (`payout`): отдельный факт с `payout_date`. Не суммируется повторно с компонентами, если уже включена в них.

Сумма компонентов одного заказа (`net_settlement`) — единственный источник денежного итога по заказу. Одна и та же сумма не попадает в две проекции.

### 3.2. Связь компонента с заказом

| Уровень связи | Признак | Как хранить |
|---|---|---|
| Заказ + товар | `order_id` + `line_id`/`sku` в источнике | `order_id` и `seller_sku`/`marketplace_product_id` |
| Только заказ | `order_id`/`posting_number`, но без товара | `order_id`, `seller_sku = NULL`, `allocation = none` |
| Только период/кабинет | нет `order_id` (хранение, штраф, реклама, общие услуги) | `order_id = NULL`, `period_key`, `allocation = period_unallocated` |

Распределение на товар — только по явно заданному методу, с `quality_status = estimated` и записанным правилом. Расход не назначается товару только по совпадению дня.

---

## 4. Расчёт прибыли `mp_net_v1` (Ozon и ЯМ)

Формула WB (КВВ) не меняется и не переиспользуется для Ozon/ЯМ. Для этих площадок вводится отдельная версия.

### 4.1. Определения

```
net_settlement(order)  = Σ signed_amount по всем компонентам с тем же (shop_uid, marketplace, order_id)
                         (включая продажу, комиссии, логистику, услуги, возвраты и их сторно)
profit_mp_v1(order)    = net_settlement(order) - cost(order) - allocated_advert(order)
period_costs           = хранение, штрафы, общие услуги без order_id — отдельная строка периода,
                         НЕ вычитаются из прибыли заказа, пока не распределены по явному методу
```

- `net_settlement` уже содержит комиссию и логистику, поэтому их **нельзя вычитать повторно**.
- `cost` — себестоимость из внутреннего снимка (`cost` с effective date, источником и единицей). Нет снимка → `NULL`.
- `allocated_advert` — только по явно заданному методу; иначе `NULL`/вне прибыли заказа.

### 4.2. Пошаговый алгоритм

1. Выбрать строки продажи за период по `sale_date` (фильтр) — без смешивания с `transaction_date`.
2. Для каждого `order_id` собрать компоненты (`financial_components`) из фактических операций площадки.
3. Проверить покрытие (§5):
   - нет строки продажи → `net_settlement = NULL`, `quality_status = missing`;
   - нет операций по заказу, хотя период закрыт → `NULL`, `missing`;
   - операции есть, но отсутствует обязательный тип компонента (например, комиссия) → `partial`, сумма считается только по полученным компонентам и помечается как неполная;
   - в отчёте есть сумма выплаты `payout_amount` и `Σ signed` расходится с ней → записать `reconciliation_diff`, статус `partial`.
4. Возвраты: строка возврата (`record_type = return`) ссылается на исходный заказ. Исходная строка продажи не изменяется. Сторно комиссии и возвратная логистика приходят как компоненты площадки; если сторно не найдено — `partial`, не предполагать автоматически.
5. Себестоимость возвращённого товара: возврат на склад отдельным событием в v1 не моделируется. Для возвращённого заказа `cost` сохраняется, но `profit_mp_v1` получает статус `partial` с причиной `stock_return_unknown`.
6. Итог по площадке и валюте: `profit_mp_v1` суммируется только по строкам со статусом `actual`; строки `estimated`/`partial` показываются отдельной суммой с меткой. Общий итог без разбивки по статусу запрещён.

### 4.3. Что отдаёт API на уровне строки

```
net_profit      — только если quality_status = actual; иначе null (не 0)
net_profit_est  — опционально: оценка по тарифу, всегда с quality_status = estimated и method
```

Это то же правило, что для WB в `live-sales`: при `is_estimated = true` прибыль = `null`, UI рисует `~` (Session 3).

---

## 5. Возвраты Ozon и ЯМ

### 5.1. Что искать

| Площадка | Поля связи | Тип операции |
|---|---|---|
| Ozon | `posting_number` (связь с заказом); ID операции из finance v3 | Типы операций возврата и обратной доставки — **брать из справочника типов, версионировать mapping**; неизвестный тип → `other_fee` с исходной меткой |
| ЯМ | `returnNumber`, `orderId` в отчёте «Невыкупы и возвраты»; `transactionId` в «Платежах» | Тип транзакции из отчёта «Платежи» / «Стоимость услуг» |

Конкретные названия типов операций Ozon в этой спецификации не фиксируются: их нужно взять из живого ответа finance v3 через фикстуры, а не из памяти.

### 5.2. Связывание

- Возврат связывается с заказом по `posting_number` (Ozon) или `orderId` (ЯМ).
- Если возврат не связан с заказом (нет ID) — хранить как `record_type = return` с `order_id = NULL` и статусом `partial`.
- Идемпотентность: ключ `(shop_uid, marketplace, source_system, source_record_id, line_id, record_type)`. Повторная синхронизация не создаёт дублей.

---

## 6. Статусы `estimated / actual / partial / missing`

| Статус | Когда | Что отдаёт API |
|---|---|---|
| `actual` | Строка продажи есть; все обязательные компоненты для модели получены из финансового источника; период закрыт; `Σ signed` совпадает с `payout_amount` в пределах tolerance | Значение, прибыль разрешена |
| `partial` | Продажа есть, но отсутствует хотя бы один обязательный компонент, сторно возврата, либо период не закрыт, либо расхождение с выплатой | Значение с меткой `partial`, прибыль → `null` |
| `estimated` | Значение получено расчётом: тариф-калькулятор, распределение, процент | Значение с `method`, прибыль → `null` в основном поле |
| `missing` | Источника нет (нет продажи или операций) | `null` |
| `stale` | Последняя успешная синхронизация старше порога | Значение сохраняется, с предупреждением |

Правила:
- `estimated` никогда не маркируется как `actual`.
- Тариф-калькулятор (например, `crm_app/services/marketplaces/ozon_calc.py`) даёт только `estimated`. Его результат не записывается в поля `commission`/`logistics` как факт.
- Пустой ответ финансового метода ≠ ноль. Пустой ответ при закрытом периоде → `missing`, при незакрытом → `partial`.
- Tolerance сверки с выплатой: **TBD**, согласовать до сравнения (G2 §7). В спецификации число не задаётся.

---

## 7. JSON-структура для Unified Ledger (Ozon/ЯМ)

Дополнение к строке из G2 §3.1. Числа ниже — **иллюстративные структуры**, не реальные данные.

```json
{
  "ledger_entry_id": "01J...",
  "marketplace": "ozon",
  "shop_uid": "shop-123",
  "order_id": "<posting_number>",
  "source_record_id": "<finance operation id>",
  "record_type": "sale",
  "sale_date": "2026-10-18T00:00:00Z",
  "quantity": "1",
  "price": "<decimal string>",
  "price_basis": "marketplace_reported",
  "commission": null,
  "logistics": null,
  "payout_amount": null,
  "cost": null,
  "currency": "RUB",
  "quality_status": "missing",
  "source_endpoint": "POST /v3/finance/transaction/list",
  "mapping_version": "marketplace-map-v1",

  "net_settlement": {
    "amount": null,
    "currency": "RUB",
    "method": "sum_signed_components_v1",
    "quality_status": "missing",
    "component_count": 0,
    "reconciliation_diff": null,
    "as_of": "2026-10-19T00:00:00Z"
  },

  "profit": {
    "formula_version": "mp_net_v1",
    "net_profit": null,
    "quality_status": "missing",
    "reason": "no_finance_components",
    "inputs": {
      "net_settlement": null,
      "cost": null,
      "allocated_advert": null
    }
  },

  "coverage": {
    "sale_row": "present",
    "commission": "missing",
    "logistics": "missing",
    "services": "missing",
    "returns": "not_checked",
    "payout": "missing",
    "period_closed": false
  },

  "financial_components": [
    {
      "component_id": "01J...",
      "record_type": "commission",
      "source_operation_type": "<raw type from source>",
      "source_name": "<raw name from source>",
      "signed_amount": "-0.00",
      "currency": "RUB",
      "order_id": "<posting_number>",
      "allocation": "order",
      "quality_status": "actual",
      "source_endpoint": "POST /v3/finance/transaction/list",
      "mapping_version": "marketplace-map-v1"
    }
  ]
}
```

Правила полей:
- `net_profit` — строка или `null`. Нулём не подменяется.
- `coverage` — раздельное покрытие по статьям; нужно UI для подписи «—» и `~`.
- `reason` — код причины (`no_finance_components`, `partial_components`, `stock_return_unknown`, `period_open`, `reconciliation_diff`).
- `financial_components` — дочерняя проекция; `signed_amount` с направлением, `source_operation_type` сохраняется для диагностики.
- Поля `commission`/`logistics`/`payout_amount` на верхнем уровне заполняются только при `actual` или `partial` с указанием статуса; при `estimated` — `null`, оценка живёт в `profit.inputs` с методом.

---

## 8. Нерешённые вопросы (блокеры до реализации)

1. Точные имена и схемы: Ozon finance v3, FBO-метод, методы возвратов Ozon, ЯМ-отчёты по полям. Нужны OpenAPI-снимки и контрольные ответы.
2. Справочник типов операций Ozon (какие типы считать комиссией, логистикой, возвратом, услугой). Без справочника — `other_fee`.
3. Порог закрытия периода (лаг финансовых операций) для Ozon и ЯМ.
4. Tolerance сверки `Σ signed` с выплатой.
5. Метод распределения рекламы для Ozon/ЯМ (сейчас в `live-sales` только WB-оценка по выручке дня).
6. Возврат на склад и себестоимость возвращённого товара.

---

## 9. Приёмка этой спецификации

- Источники данных перечислены для Ozon и ЯМ с пометкой «подтверждено в G2» или «кандидат».
- Алгоритм прибыли не использует `forPay`; WB-формула не меняется.
- Разделение estimated / actual / partial / missing задано в §6, правило `null ≠ 0` — в §4.3 и §7.
- Перечислены текущие расхождения кода (§1) с путями файлов и строками.
- Реализация, тесты и миграции в этом документе не выполнялись.
