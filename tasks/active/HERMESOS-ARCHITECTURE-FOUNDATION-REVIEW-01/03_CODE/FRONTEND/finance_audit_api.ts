// ── Finance Audit (аудит удержаний WB) ─────────────────────────────────────
//
// Отдельный файл, а не endpoints.ts: тот в правках параллельной сессии,
// коммитить его целиком нельзя. Использует общие authFetch/API_CONFIG.

import { API_CONFIG } from './env';
import { authFetch, PaywallError } from './endpoints';

export interface FinanceAuditKpi {
  penalty_total: number;
  storage_total: number;
  deduction_total: number;
  ops_count: number;
}

export interface TopPenaltyRow {
  nm_id: string | null;
  name: string | null;
  penalty_total: number;
  ops_count: number;
}

export interface WeeklyPenaltyPoint {
  week: string; // дата начала ISO-недели (понедельник), YYYY-MM-DD
  penalty: number;
  storage: number;
  deduction: number;
}

export interface FinanceAuditDataQuality {
  is_estimated: boolean;
  message: string;
  complete_periods: number;
  rows: number;
}

export interface FinanceAuditResponse {
  shop_uid: string;
  kpi: FinanceAuditKpi;
  top_penalties: TopPenaltyRow[];
  weekly: WeeklyPenaltyPoint[];
  data_quality: FinanceAuditDataQuality;
}

export type FinanceAuditStatus =
  | 'loading'
  | 'ok'            // есть данные
  | 'no-data'       // магазина WB / finance-строк нет
  | 'paywall'       // нужен платный тариф (402)
  | 'error';

export interface FinanceAuditResult {
  status: FinanceAuditStatus;
  data?: FinanceAuditResponse;
  message?: string;
}

/**
 * Аудит удержаний: KPI + топ-5 штрафов + недельная динамика.
 *
 * Различаем «нет данных» и «нет доступа»: виджет дашборда должен показать
 * честное пустое состояние, а не молчать и не врать нулями.
 */
export async function fetchFinanceAudit(): Promise<FinanceAuditResult> {
  let res: Response;
  try {
    res = await authFetch(`${API_CONFIG.baseUrl}/api/modules/finance-audit`);
  } catch {
    return { status: 'error', message: 'Не удалось загрузить данные' };
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body?.detail;
    if (res.status === 402 && detail?.feature) {
      return {
        status: 'paywall',
        message: detail?.message || 'Модуль доступен на платном тарифе',
      };
    }
    // 400 «нет подключенного магазина WB» — это не ошибка виджета,
    // а отсутствие данных для аудита.
    if (res.status === 400) {
      return {
        status: 'no-data',
        message: typeof detail === 'string' ? detail : detail?.message || 'Нет данных для аудита',
      };
    }
    return {
      status: 'error',
      message: typeof detail === 'string' ? detail : detail?.message || `HTTP ${res.status}`,
    };
  }
  return { status: 'ok', data: await res.json() };
}
