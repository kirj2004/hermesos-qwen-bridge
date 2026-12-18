// ── WB Finance vertical slice (offline fixture prototype) ─────────────────
// The backend route is opt-in via HERMESOS_WB_FINANCE_OFFLINE=1.  This client
// never falls back to a production endpoint and never sends a mode other than
// offline_fixture.

import { API_CONFIG } from "./env";
import { authFetch } from "./endpoints";

export type WbFinanceState =
  "success" | "partial" | "empty" | "unavailable" | "error";

export type FinanceActualByOperation = Record<
  string,
  Record<string, string | null>
>;

export interface WbFinanceResponse {
  schema_version: string;
  mode: string;
  trust_state: string;
  scenario: string;
  synthetic_data: boolean;
  period: [string, string];
  currency: string | null;
  state: WbFinanceState;
  reasons: string[];
  unknowns: string[];
  finance: {
    completeness_state: string;
    completeness_reason: string | null;
    row_count: number;
    page_count: number;
    terminal_status: number | null;
    source: string | null;
    method: string | null;
    endpoint: string | null;
    retrieved_at: string | null;
    result_kind: string;
    traversal_complete: boolean;
    field_completeness_state: string;
    missing_fields: string[];
    actual_by_operation: FinanceActualByOperation;
  };
  storage: {
    requested: boolean;
    state: string;
    completeness_state: string | null;
    completeness_reason: string | null;
    actual_total: string | null;
    observed_total: string | null;
    is_complete_actual_total: boolean;
    task_id: string | null;
    document_sha256: string | null;
    currency: string | null;
    contract_limitation: string | null;
  };
  figures: {
    net_profit: string | null;
    margin_pct: string | null;
    totals: string | null;
  };
  limitations: string[];
  transport_calls: Array<{ method: string; cursor: number }>;
  storage_transport_calls: number;
}

export type WbFinanceQuery = {
  scenario: string;
  periodStart: string;
  periodEnd: string;
  reportId: number;
};

export type WbFinanceResult =
  | { status: "ok"; data: WbFinanceResponse }
  | { status: "error"; message: string };

const OFFLINE_MODE = "offline_fixture";
const DEFAULT_SCENARIO = "storage_partial";
const DEFAULT_PERIOD_START = "2026-12-08";
const DEFAULT_PERIOD_END = "2026-12-14";
const DEFAULT_REPORT_ID = 123456;

export function defaultWbFinanceQuery(): WbFinanceQuery {
  return {
    scenario: DEFAULT_SCENARIO,
    periodStart: DEFAULT_PERIOD_START,
    periodEnd: DEFAULT_PERIOD_END,
    reportId: DEFAULT_REPORT_ID,
  };
}

export async function fetchWbFinanceOverview(
  query: WbFinanceQuery,
  init?: RequestInit,
): Promise<WbFinanceResult> {
  const params = new URLSearchParams({
    mode: OFFLINE_MODE,
    scenario: query.scenario,
    period_start: query.periodStart,
    period_end: query.periodEnd,
    report_id: String(query.reportId),
  });
  try {
    const res = await authFetch(
      `${API_CONFIG.baseUrl}/api/wb-finance/offline/overview?${params.toString()}`,
      init,
    );
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      const detail = (body as { detail?: string | { message?: string } } | null)
        ?.detail;
      const message =
        typeof detail === "string"
          ? detail
          : detail && typeof detail === "object" && "message" in detail
            ? (detail.message ?? `HTTP ${res.status}`)
            : `HTTP ${res.status}`;
      if (res.status === 401 || res.status === 403) {
        return { status: "error", message: "Нет доступа к финансовым данным" };
      }
      if (res.status === 429) {
        return {
          status: "error",
          message: "Слишком много запросов; повторите позже",
        };
      }
      if (res.status >= 500) {
        return { status: "error", message: "Сервис временно недоступен" };
      }
      return { status: "error", message };
    }
    return { status: "ok", data: (await res.json()) as WbFinanceResponse };
  } catch {
    return { status: "error", message: "Не удалось загрузить данные" };
  }
}
