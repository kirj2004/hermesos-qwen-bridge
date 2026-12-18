import { DashboardShell } from "@/components/layout/DashboardShell";
import { WbFinanceClient } from "@/components/finance/WbFinanceClient";

export default function WbFinancePage() {
  return (
    <DashboardShell>
      <div>
        <h1 className="text-heading font-semibold text-text-1">
          Wildberries Finance
        </h1>
        <p className="text-body text-text-3">
          Локальный offline-срез: операции, хранение и честные состояния. Данные
          синтетические и не являются production-результатом.
        </p>
      </div>
      <WbFinanceClient />
    </DashboardShell>
  );
}
