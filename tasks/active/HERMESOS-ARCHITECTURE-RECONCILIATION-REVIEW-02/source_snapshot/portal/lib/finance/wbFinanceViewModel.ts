import type {
  FinanceActualByOperation,
  WbFinanceResponse,
  WbFinanceState,
} from "@/lib/api/wbFinance";

const RUB_FIELDS = [
  "retailAmount",
  "forPay",
  "ppvzSalesCommission",
  "acquiringFee",
  "deliveryService",
  "paidStorage",
  "paidAcceptance",
  "penalty",
  "deduction",
  "additionalPayment",
] as const;

export type StateMeta = {
  label: string;
  note: string;
  variant: "success" | "warning" | "info" | "danger";
};

export function stateMeta(state: WbFinanceState): StateMeta {
  switch (state) {
    case "success":
      return {
        label: "Полный результат",
        note: "Данные получены, обход завершён и поле-структура проверена.",
        variant: "success",
      };
    case "partial":
      return {
        label: "Частичный результат",
        note: "Часть данных доступна; отсутствующие элементы не подменены нулями.",
        variant: "warning",
      };
    case "empty":
      return {
        label: "Нет данных за период",
        note: "Ответ явно пустой; это не ноль поштучных операций.",
        variant: "info",
      };
    case "unavailable":
      return {
        label: "Данные недоступны",
        note: "Источник не вернул подтверждённый результат.",
        variant: "danger",
      };
    case "error":
      return {
        label: "Ошибка",
        note: "Запрос не выполнен или ответ некорректен.",
        variant: "danger",
      };
  }
}

export function formatPeriod(period: [string, string]): string {
  const [start, end] = period;
  const fmt = (value: string) => {
    const [y, m, d] = value.split("-");
    return `${d}.${m}.${y}`;
  };
  return `${fmt(start)} — ${fmt(end)}`;
}

export function fmtRub(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return `${number.toLocaleString("ru-RU", {
    style: "currency",
    currency: "RUB",
    maximumFractionDigits: 0,
  })}`;
}

export function fmtSignedRub(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const sign = number < 0 ? "−" : "";
  const absolute = Math.abs(number).toLocaleString("ru-RU", {
    maximumFractionDigits: 0,
  });
  return `${sign}${absolute} ₽`;
}

export function hasMissingFields(data: WbFinanceResponse): boolean {
  return data.finance.missing_fields.length > 0;
}

export function missingFieldLabel(field: string): string {
  return field
    .replace(/([A-Z])/g, " $1")
    .replace(/^./, (char) => char.toUpperCase());
}

export function storageSummary(data: WbFinanceResponse): string {
  const storage = data.storage;
  if (!storage.requested) return "Хранение не запрашивалось.";
  if (storage.state === "actual" && storage.actual_total !== null) {
    return `Фактический итог: ${fmtRub(storage.actual_total)}.`;
  }
  if (storage.observed_total !== null) {
    return `Наблюдаемая сумма: ${fmtRub(storage.observed_total)}. Фактический итог недоступен.`;
  }
  return "Фактический итог недоступен; наблюдаемая сумма не подтверждена.";
}

export function operationEntries(
  actualByOperation: FinanceActualByOperation,
): Array<{ seller: string; field: string; value: string | null }> {
  const entries: Array<{
    seller: string;
    field: string;
    value: string | null;
  }> = [];
  for (const [seller, values] of Object.entries(actualByOperation)) {
    for (const field of RUB_FIELDS) {
      entries.push({
        seller,
        field,
        value: values[field] ?? null,
      });
    }
  }
  return entries;
}

export function dataQualityNote(data: WbFinanceResponse): string | null {
  if (hasMissingFields(data)) {
    return `Недостающие финансовые поля: ${data.finance.missing_fields
      .map(missingFieldLabel)
      .join(", ")}. Они не приравнены к нулю.`;
  }
  if (data.state === "partial") {
    return "Часть данных недоступна. Отображается только то, что подтверждено.";
  }
  if (data.state === "unavailable") {
    return "Данные недоступны. Нули не используются вместо отсутствующих значений.";
  }
  if (data.state === "empty") {
    return "За период нет данных. Это не пустая таблица нулей.";
  }
  return null;
}

export function limitationsText(data: WbFinanceResponse): string[] {
  return data.limitations.filter((item) => item.trim().length > 0);
}

export function hasTransportErrors(data: WbFinanceResponse): boolean {
  return data.transport_calls.some((call) => call.method !== "GET");
}
