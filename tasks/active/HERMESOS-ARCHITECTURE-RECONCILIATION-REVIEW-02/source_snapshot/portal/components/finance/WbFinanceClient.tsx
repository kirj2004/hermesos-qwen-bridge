"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { NoteBox } from "@/components/ui/NoteBox";
import {
  fetchWbFinanceOverview,
  defaultWbFinanceQuery,
  type WbFinanceResponse,
  type WbFinanceState,
} from "@/lib/api/wbFinance";
import {
  dataQualityNote,
  formatPeriod,
  hasMissingFields,
  hasTransportErrors,
  limitationsText,
  operationEntries,
  stateMeta,
  storageSummary,
  fmtRub,
} from "@/lib/finance/wbFinanceViewModel";

const SCENARIOS: Array<{ id: string; label: string }> = [
  { id: "finance_complete", label: "Полный" },
  { id: "finance_missing_field", label: "Неполное поле" },
  { id: "finance_partial", label: "Промежуточный пустой" },
  { id: "finance_empty_documented", label: "Явный пустой 204" },
  { id: "finance_transport_error", label: "Таймаут" },
  { id: "finance_http_500", label: "HTTP 500" },
  { id: "storage_partial", label: "Хранение: offline receipt" },
  { id: "storage_empty_204", label: "Хранение: пустой 204" },
  { id: "storage_timeout", label: "Хранение: ожидание" },
];

function StateBadge({ state }: { state: WbFinanceState }) {
  const meta = stateMeta(state);
  return (
    <span
      className={`inline-flex items-center rounded-full border px-sp2 py-sp1 text-caption ${
        meta.variant === "success"
          ? "border-success/40 bg-success/10 text-success"
          : meta.variant === "warning"
            ? "border-warning/40 bg-warning/10 text-warning"
            : meta.variant === "info"
              ? "border-info/40 bg-info/10 text-info"
              : "border-danger/40 bg-danger/10 text-danger"
      }`}
    >
      {meta.label}
    </span>
  );
}

function Skeleton() {
  return (
    <div
      className="space-y-sp4"
      aria-busy="true"
      aria-label="Загрузка финансовых данных"
    >
      <div className="h-8 w-64 animate-pulse rounded bg-bg-2" />
      <div className="h-4 w-96 max-w-full animate-pulse rounded bg-bg-2" />
      <div className="grid grid-cols-1 gap-sp4 md:grid-cols-3">
        {[0, 1, 2].map((index) => (
          <div key={index} className="h-24 animate-pulse rounded-lg bg-bg-2" />
        ))}
      </div>
      <div className="h-64 animate-pulse rounded-lg bg-bg-2" />
    </div>
  );
}

export function WbFinanceClient() {
  const [data, setData] = useState<WbFinanceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [scenario, setScenario] = useState(defaultWbFinanceQuery().scenario);
  const [refreshKey, setRefreshKey] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await fetchWbFinanceOverview({
        scenario,
        periodStart: defaultWbFinanceQuery().periodStart,
        periodEnd: defaultWbFinanceQuery().periodEnd,
        reportId: defaultWbFinanceQuery().reportId,
      });
      if (result.status === "error") {
        setData(null);
        setError(result.message);
      } else {
        setData(result.data);
      }
    } catch {
      setData(null);
      setError("Не удалось загрузить данные");
    } finally {
      setLoading(false);
    }
  }, [scenario]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  if (loading && !data) {
    return <Skeleton />;
  }

  if (error || !data) {
    return (
      <NoteBox variant="danger" title="Не удалось получить финансовые данные">
        {error || "Данные недоступны."}
        <div className="mt-sp3">
          <Button
            onClick={() => setRefreshKey((key) => key + 1)}
            variant="secondary"
          >
            Повторить
          </Button>
        </div>
      </NoteBox>
    );
  }

  const meta = stateMeta(data.state);
  const entries = operationEntries(data.finance.actual_by_operation);
  const quality = dataQualityNote(data);
  const limitations = limitationsText(data);
  const transportHasNonGet = hasTransportErrors(data);

  return (
    <div className="space-y-sp4">
      <div className="flex flex-col gap-sp2 md:flex-row md:items-start md:justify-between">
        <div>
          <div
            className="flex flex-wrap items-center gap-sp2"
            data-testid="wb-finance-state"
          >
            <h2 className="text-title font-medium text-text-1">
              Wildberries Finance
            </h2>
            <StateBadge state={data.state} />
            {data.synthetic_data && (
              <span className="rounded-full border border-warning/40 bg-warning/10 px-sp2 py-sp1 text-caption text-warning">
                OFFLINE FIXTURE
              </span>
            )}
          </div>
          <p className="mt-sp1 text-body text-text-3">
            Период: {formatPeriod(data.period)} ·{" "}
            {data.currency ?? "валюта не указана"} · {data.finance.row_count}{" "}
            строк · {data.finance.page_count} страниц
          </p>
        </div>
        <div className="flex items-center gap-sp2">
          <Button
            onClick={() => setRefreshKey((key) => key + 1)}
            variant="secondary"
            disabled={loading}
          >
            {loading ? "Обновление…" : "Обновить"}
          </Button>
        </div>
      </div>

      <NoteBox
        variant={data.trust_state === "offline_fixture" ? "info" : "danger"}
        title="Режим источника"
      >
        {data.trust_state === "offline_fixture"
          ? "Это локальный offline-фикстуральный срез. Данные синтетические; они не являются production-результатом Wildberries Finance."
          : "Недопустимый режим источника: ожидался offline_fixture. Запрос отклонён."}
      </NoteBox>

      {quality && (
        <NoteBox variant={meta.variant} title="Состояние данных">
          {quality}
        </NoteBox>
      )}

      {transportHasNonGet && (
        <NoteBox variant="danger" title="Недопустимый transport">
          Обходные вызовы отличаются от GET. Офлайн-срез должен использовать
          только GET.
        </NoteBox>
      )}

      {hasMissingFields(data) && (
        <NoteBox variant="warning" title="Недостающие финансовые поля">
          {data.finance.missing_fields.join(", ")}. Значения не заменены нулями.
        </NoteBox>
      )}

      <div className="grid grid-cols-1 gap-sp4 md:grid-cols-4">
        <Card>
          <p className="text-caption text-text-3">Строк</p>
          <p className="mt-sp1 text-text-1">{data.finance.row_count}</p>
        </Card>
        <Card>
          <p className="text-caption text-text-3">Страниц</p>
          <p className="mt-sp1 text-text-1">{data.finance.page_count}</p>
        </Card>
        <Card>
          <p className="text-caption text-text-3">Терминальный статус</p>
          <p className="mt-sp1 text-text-1">
            {data.finance.terminal_status ?? "—"}
          </p>
        </Card>
        <Card>
          <p className="text-caption text-text-3">Полнота полей</p>
          <p className="mt-sp1 text-text-1">
            {data.finance.field_completeness_state}
          </p>
        </Card>
      </div>

      <Card>
        <div className="flex flex-col gap-sp2 md:flex-row md:items-start md:justify-between">
          <div>
            <h3 className="text-title font-medium text-text-1">Операции</h3>
            <p className="text-body text-text-3">
              Тип: {data.finance.result_kind} · обход:{" "}
              {data.finance.traversal_complete ? "завершён" : "не завершён"}
            </p>
          </div>
          <p className="text-caption text-text-3">
            Источник: {data.finance.source ?? "—"} ·{" "}
            {data.finance.method ?? "—"}
          </p>
        </div>
        {entries.length === 0 ? (
          <p className="mt-sp4 text-body text-text-3">
            Нет операций для отображения. Это не ноль выручки.
          </p>
        ) : (
          <div
            className="mt-sp4 overflow-x-auto"
            data-testid="wb-finance-operations"
          >
            <table className="w-full text-body">
              <thead>
                <tr className="text-caption text-text-3 border-b border-bg-3">
                  <th className="py-sp2 pr-sp4 text-left font-normal">
                    Продавец
                  </th>
                  <th className="py-sp2 pr-sp4 text-left font-normal">
                    Показатель
                  </th>
                  <th className="py-sp2 text-right font-normal">Сумма</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => (
                  <tr
                    key={`${entry.seller}:${entry.field}`}
                    className="border-b border-bg-2"
                  >
                    <td className="py-sp2 pr-sp4 text-text-1">
                      {entry.seller}
                    </td>
                    <td className="py-sp2 pr-sp4 text-text-3">{entry.field}</td>
                    <td
                      data-testid={
                        entry.value === null
                          ? "wb-finance-missing-value"
                          : undefined
                      }
                      className={`py-sp2 text-right tnum ${
                        entry.value === null ? "text-text-4" : "text-text-1"
                      }`}
                    >
                      {entry.value === null ? "—" : fmtRub(entry.value)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div data-testid="wb-finance-storage">
        <Card>
          <h3 className="text-title font-medium text-text-1">Хранение</h3>
          <p className="mt-sp1 text-body text-text-3">{storageSummary(data)}</p>
          <div className="mt-sp3 grid grid-cols-1 gap-sp2 text-body md:grid-cols-3">
            <p className="text-text-3">
              Состояние: {data.storage.state}
              {data.storage.completeness_state
                ? ` · ${data.storage.completeness_state}`
                : ""}
            </p>
            <p className="text-text-3">
              Фактический итог:{" "}
              {data.storage.actual_total === null
                ? "—"
                : fmtRub(data.storage.actual_total)}
            </p>
            <p className="text-text-3">
              Наблюдаемая сумма:{" "}
              {data.storage.observed_total === null
                ? "—"
                : fmtRub(data.storage.observed_total)}
            </p>
          </div>
          <p className="mt-sp2 text-caption text-text-3">
            Является ли наблюдаемая сумма полным фактическим итогом:{" "}
            {data.storage.is_complete_actual_total ? "да" : "нет"}
          </p>
          {data.storage.contract_limitation && (
            <p className="mt-sp2 text-caption text-text-3">
              Ограничение контракта: {data.storage.contract_limitation}
            </p>
          )}
        </Card>
      </div>

      <Card>
        <h3 className="text-title font-medium text-text-1">
          Ограничения и причины
        </h3>
        <ul className="mt-sp2 list-disc space-y-sp1 pl-sp4 text-body text-text-3">
          {limitations.map((item) => (
            <li key={item}>{item}</li>
          ))}
          {data.reasons.map((item) => (
            <li key={`reason:${item}`}>{item}</li>
          ))}
          {data.unknowns.map((item) => (
            <li key={`unknown:${item}`}>{item}</li>
          ))}
        </ul>
      </Card>

      <div className="flex flex-wrap items-center gap-sp2">
        <span className="text-caption text-text-3">Сценарий:</span>
        {SCENARIOS.map((item) => (
          <Button
            key={item.id}
            onClick={() => setScenario(item.id)}
            variant={scenario === item.id ? "primary" : "secondary"}
            disabled={loading}
          >
            {item.label}
          </Button>
        ))}
      </div>
    </div>
  );
}
