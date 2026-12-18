import { test, expect } from "@playwright/test";

const BASE_URL =
  process.env.HERMESOS_E2E_BASE_URL ??
  process.env.PLAYWRIGHT_BASE_URL ??
  "http://127.0.0.1:3000";

type Payload = Record<string, unknown>;

const SELLER = "Synthetic WB Seller";
const FIELDS = [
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
];

function basePayload(): Payload {
  return {
    schema_version: "wb-finance-offline/1",
    mode: "offline_fixture",
    trust_state: "offline_fixture",
    scenario: "finance_complete",
    synthetic_data: true,
    period: ["2026-12-08", "2026-12-14"],
    currency: "RUB",
    state: "success",
    reasons: [],
    unknowns: [],
    finance: {
      completeness_state: "complete",
      completeness_reason: null,
      row_count: 3,
      page_count: 3,
      terminal_status: 204,
      source: "postV1SalesReportsDetailedReportId",
      method: "postV1SalesReportsDetailedReportId",
      endpoint: "/api/finance/v1/sales-reports/detailed/{reportId}",
      retrieved_at: "2026-12-17T20:00:00+00:00",
      result_kind: "complete",
      traversal_complete: true,
      field_completeness_state: "complete",
      missing_fields: [],
      actual_by_operation: {
        [SELLER]: Object.fromEntries(FIELDS.map((field) => [field, "100.00"])),
      },
    },
    storage: {
      requested: false,
      state: "not_requested",
      completeness_state: "not_requested",
      completeness_reason: "storage_not_requested",
      actual_total: null,
      observed_total: null,
      is_complete_actual_total: false,
      task_id: null,
      document_sha256: null,
      currency: null,
      contract_limitation: "paidStorage was not requested.",
    },
    figures: { net_profit: null, margin_pct: null, totals: null },
    limitations: [
      "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
    ],
    transport_calls: [
      { method: "GET", cursor: 0 },
      { method: "GET", cursor: 2 },
      { method: "GET", cursor: 3 },
    ],
    storage_transport_calls: 0,
  };
}

function payloadFor(scenario: string): Payload {
  const data = basePayload();
  data.scenario = scenario;
  if (scenario === "finance_complete") {
    data.state = "success";
    data.finance = {
      ...(data.finance as object),
      completeness_state: "complete",
      row_count: 3,
      page_count: 3,
      terminal_status: 204,
      result_kind: "complete",
      traversal_complete: true,
      field_completeness_state: "complete",
      missing_fields: [],
      actual_by_operation: {
        [SELLER]: Object.fromEntries(FIELDS.map((field) => [field, "100.00"])),
      },
    };
    return data;
  }
  if (scenario === "finance_missing_field") {
    data.state = "partial";
    data.reasons = ["missing_financial_field"];
    data.unknowns = ["missing_financial_field", "missing_field:penalty"];
    data.finance = {
      ...(data.finance as object),
      completeness_state: "complete",
      result_kind: "partial",
      field_completeness_state: "partial",
      missing_fields: ["penalty"],
      actual_by_operation: {
        [SELLER]: Object.fromEntries(
          FIELDS.map((field) => [field, field === "penalty" ? null : "100.00"]),
        ),
      },
    };
    data.limitations = [
      "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
      "Missing financial field(s) penalty are not treated as zero.",
    ];
    return data;
  }
  if (scenario === "finance_empty_documented") {
    data.state = "empty";
    data.finance = {
      ...(data.finance as object),
      completeness_state: "empty_complete",
      row_count: 0,
      page_count: 1,
      terminal_status: 204,
      result_kind: "empty",
      traversal_complete: true,
      field_completeness_state: "complete",
      missing_fields: [],
      actual_by_operation: {},
    };
    data.limitations = [
      "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
      "Documented 204 empty response; no rows were returned.",
    ];
    return data;
  }
  if (
    scenario === "finance_transport_error" ||
    scenario === "finance_http_500"
  ) {
    data.state = "partial";
    data.reasons = ["finance_incomplete"];
    data.unknowns = ["finance_traversal_incomplete"];
    data.finance = {
      ...(data.finance as object),
      completeness_state: "partial",
      row_count: 2,
      page_count: 2,
      terminal_status: scenario === "finance_http_500" ? 500 : null,
      result_kind: "partial",
      traversal_complete: false,
      field_completeness_state: "complete",
      missing_fields: [],
      actual_by_operation: {
        [SELLER]: Object.fromEntries(FIELDS.map((field) => [field, "100.00"])),
      },
    };
    data.limitations = [
      "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
      "Traversal is incomplete; partial rows are not a complete period.",
    ];
    return data;
  }
  if (
    scenario === "storage_partial" ||
    scenario === "storage_empty_204" ||
    scenario === "storage_timeout"
  ) {
    data.state = "partial";
    data.storage = {
      requested: true,
      state: "unavailable",
      completeness_state: "unavailable",
      completeness_reason: "invalid_terminal_evidence",
      actual_total: null,
      observed_total: null,
      is_complete_actual_total: false,
      task_id: "offline-task-1",
      document_sha256: null,
      currency: "RUB",
      contract_limitation:
        "Pinned contract documents no per-day coverage or currency field.",
    };
    data.limitations = [
      "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
      "Offline paidStorage receipt is not a production actual total.",
    ];
    return data;
  }
  return data;
}

async function mockWbFinance(
  page: import("@playwright/test").Page,
  options: { scenario?: string; status?: number } = {},
): Promise<void> {
  const { scenario = "finance_complete", status = 200 } = options;
  await page.route("**/api/wb-finance/offline/overview*", async (route) => {
    if (status !== 200) {
      await route.fulfill({
        status,
        contentType: "application/json; charset=utf-8",
        body: JSON.stringify({ detail: "backend_error" }),
      });
      return;
    }
    const requested =
      new URL(route.request().url()).searchParams.get("scenario") ?? scenario;
    await route.fulfill({
      status: 200,
      contentType: "application/json; charset=utf-8",
      body: JSON.stringify(payloadFor(requested)),
    });
  });
}

function unavailablePayload(): Payload {
  const data = payloadFor("storage_partial");
  data.state = "unavailable";
  data.reasons = ["source_unavailable"];
  data.unknowns = ["source_unavailable"];
  data.finance = {
    ...(data.finance as object),
    completeness_state: "unavailable",
    result_kind: "unavailable",
    traversal_complete: false,
    missing_fields: [],
    actual_by_operation: {},
  };
  data.limitations = [
    "OFFLINE FIXTURE — SYNTHETIC DATA, NOT PRODUCTION WILDBERIES FINANCE.",
    "The source did not return a complete result.",
  ];
  return data;
}

test.describe("WB Finance offline vertical slice UI", () => {
  test("shows partial, success, missing field and empty states", async ({
    page,
  }) => {
    await mockWbFinance(page);

    await page.goto(new URL("/finance/wb", BASE_URL).toString(), {
      waitUntil: "commit",
      timeout: 60_000,
    });

    await expect(page.getByTestId("wb-finance-state")).toContainText(
      "Частичный результат",
    );
    await expect(page.getByTestId("wb-finance-state")).toContainText(
      "OFFLINE FIXTURE",
    );

    await page.getByRole("button", { name: "Полный", exact: true }).click();
    await expect(page.getByTestId("wb-finance-state")).toContainText(
      "Полный результат",
    );

    await page
      .getByRole("button", { name: "Неполное поле", exact: true })
      .click();
    await expect(page.getByTestId("wb-finance-state")).toContainText(
      "Частичный результат",
    );
    await expect(
      page.getByText("Недостающие финансовые поля", { exact: true }),
    ).toBeVisible();
    await expect(page.getByText("penalty", { exact: true })).toBeVisible();
    await expect(
      page.getByTestId("wb-finance-missing-value").first(),
    ).toHaveText("—");

    await page
      .getByRole("button", { name: "Явный пустой 204", exact: true })
      .click();
    await expect(page.getByTestId("wb-finance-state")).toContainText(
      "Нет данных за период",
    );

    await page.getByRole("button", { name: "Таймаут", exact: true }).click();
    await expect(page.getByTestId("wb-finance-state")).toContainText(
      "Частичный результат",
    );
    await expect(page.getByText(/Traversal is incomplete/i)).toBeVisible();
  });

  for (const status of [403, 429, 500]) {
    test(`shows HTTP ${status} error without fake zeros`, async ({ page }) => {
      await mockWbFinance(page, { status });
      await page.goto(new URL("/finance/wb", BASE_URL).toString(), {
        waitUntil: "commit",
        timeout: 60_000,
      });
      await expect(
        page.getByText("Не удалось получить финансовые данные"),
      ).toBeVisible();
      const expected: Record<number, string> = {
        403: "Нет доступа к финансовым данным",
        429: "Слишком много запросов; повторите позже",
        500: "Сервис временно недоступен",
      };
      await expect(page.getByText(expected[status])).toBeVisible();
    });
  }

  test("shows an error for malformed JSON instead of a fake result", async ({
    page,
  }) => {
    await page.route("**/api/wb-finance/offline/overview*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json; charset=utf-8",
        body: "not-json",
      });
    });
    await page.goto(new URL("/finance/wb", BASE_URL).toString(), {
      waitUntil: "commit",
      timeout: 60_000,
    });
    await expect(
      page.getByText("Не удалось получить финансовые данные"),
    ).toBeVisible();
    await expect(
      page.getByText(/Не удалось загрузить данные|HTTP 200/),
    ).toBeVisible();
  });

  test("shows unavailable and error states without fake zeros", async ({
    page,
  }) => {
    await page.route("**/api/wb-finance/offline/overview*", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json; charset=utf-8",
        body: JSON.stringify(unavailablePayload()),
      });
    });
    await page.goto(new URL("/finance/wb", BASE_URL).toString(), {
      waitUntil: "commit",
      timeout: 60_000,
    });
    await expect(page.getByTestId("wb-finance-state")).toContainText(
      "Данные недоступны",
    );

    await page.route("**/api/wb-finance/offline/overview*", async (route) => {
      await route.fulfill({
        status: 500,
        contentType: "application/json; charset=utf-8",
        body: JSON.stringify({ detail: "backend_error" }),
      });
    });
    await page.getByRole("button", { name: "Полный", exact: true }).click();
    await expect(
      page.getByText("Не удалось получить финансовые данные"),
    ).toBeVisible();
  });
});
