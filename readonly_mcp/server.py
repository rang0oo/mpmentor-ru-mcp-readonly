"""Read-only Codex gateway for WB, Ozon Seller, and Ozon Performance."""

from pathlib import Path

from mcp.types import ToolAnnotations
from mcp.server.fastmcp import FastMCP

from readonly_mcp.rnp import get_product_rnp
from readonly_mcp.analytics import (explain_marketplace_metrics, check_financial_summary,
                                    reconcile_marketplace_totals)
from readonly_mcp.finance import get_ozon_finance_audit
from readonly_mcp.business_settings import get_business_settings, save_business_settings
from readonly_mcp.business_import import business_import
from readonly_mcp.business_valuation import business_valuation
from readonly_mcp.ozon_advertising import get_ozon_advertising_details
from readonly_mcp.business_reports import business_report
from readonly_mcp.expense_reports import business_expenses
from readonly_mcp.advertising_report import business_advertising
from readonly_mcp.profit_report import business_profit
from readonly_mcp.profit_inputs import save_profit_inputs
from readonly_mcp.pulse_report import business_rnp
from readonly_mcp.inventory_report import business_inventory
from readonly_mcp.dashboard_report import business_dashboard
from readonly_mcp.ozon_identity_report import ozon_product_identity
from readonly_mcp.methodology import (allocate_expense,calculate_pnl,forecast_sales,
                                      explain_business_methodology)

from core.transport import run as run_transport
from ozon_mcp.server import mcp as ozon_mcp
from ozon_perf_mcp.server import mcp as ozon_perf_mcp
from wb_mcp.server import mcp as wb_mcp


READ_ONLY_TOOLS = {
    "reconcile_marketplace_totals",
    "get_ozon_finance_audit",
    "get_ozon_advertising_details",
    "explain_marketplace_metrics",
    "check_financial_summary",
    "get_product_rnp",
    "allocate_business_expense",
    "calculate_business_pnl",
    "forecast_business_sales",
    "explain_business_methodology",
    "wb_check_auth",
    "wb_list_sections",
    "wb_get_section",
    "wb_search_methods",
    "wb_map",
    "wb_describe_method",
    "wb_call_method",
    "wb_get_raw",
    "wb_fetch_all",
    "wb_list_cabinets",
    "wb_list_workflows",
    "wb_get_workflow",
    "wb_get_sales",
    "wb_get_stocks",
    "wb_get_fbs_stocks",
    "wb_get_new_orders",
    "wb_get_prices",
    "ozon_check_auth",
    "ozon_list_sections",
    "ozon_get_section",
    "ozon_search_methods",
    "ozon_map",
    "ozon_describe_method",
    "ozon_call_method",
    "ozon_get_raw",
    "ozon_fetch_all",
    "ozon_list_cabinets",
    "ozon_list_workflows",
    "ozon_get_workflow",
    "ozon_get_products",
    "ozon_get_stocks",
    "ozon_get_prices",
    "ozon_get_fbs_unfulfilled",
    "ozon_perf_check_auth",
    "ozon_perf_list_sections",
    "ozon_perf_get_section",
    "ozon_perf_search_methods",
    "ozon_perf_map",
    "ozon_perf_describe_method",
    "ozon_perf_call_method",
    "ozon_perf_get_raw",
    "ozon_perf_fetch_all",
    "ozon_perf_list_cabinets",
    "ozon_perf_list_workflows",
    "ozon_perf_get_workflow",
}
LOCAL_BUSINESS_TOOLS = {'business_valuation','business_import','get_business_settings','save_business_settings','business_report','business_expenses','business_advertising','business_profit','save_profit_inputs','business_rnp','ozon_product_identity','business_inventory','business_dashboard'}


def build() -> FastMCP:
    gateway = FastMCP(
        "marketplaces-mcp-ru-readonly",
        instructions=(
            "Read-only access to Wildberries, Ozon Seller, and Ozon Performance. "
            "No tool that mutates marketplaces, rotates credentials, or switches cabinets is exposed."
            " save_business_settings writes only user-confirmed costs and tax settings to a local database."
            " Before profit calculations call get_business_settings; ask its questions in chat and save the answers."
            " Never assume missing costs, tax rates, VAT, or effective dates."
            " business_rnp refresh automatically verifies new/unresolved Ozon SKUs before saving; assemble only uses the local identity registry. For explicit revalidation of confirmed links use ozon_product_identity refresh with exact SKUs, or saved offline. It verifies discounted parents and records condition locally; never inherit parent cost or price. Unknown/conflicting links stay separate. Ask the user the discounted_cost questions with exact SKU, amount and effective date; save only explicitly supplied values with a unique article label and exact SKU. Parent costs are not inherited. For full RNP/funnel/cohorts and validated forecasts use business_rnp, not the compact get_product_rnp. "
            " business_rnp assemble/saved/export never fetch APIs; refresh resumes pending advertising jobs. Long refresh calls for business_rnp, business_expenses and business_advertising return in_progress before the 300s transport timeout, with run_id/progress/retry_after. Repeat the same request on demand; do not start a background worker. Successful source reads and waits are checkpointed locally for four hours; Ozon report UUIDs remain separately protected. A busy cabinet returns collection_already_running; do not duplicate its collection. "
            " Distinguish order-cohort buyouts from financial-report units and forecast from realized revenue. "
            " Inspect forecast backtest errors and explicitly flag a model that underperforms the previous-period baseline. "
            " Organic orders cannot be inferred by subtracting overlapping ad attributions. "
            " For reviewed chat/CSV/XLSX local inputs use business_import: template, preview/review, then commit only after explicit user approval of that preview_id. Never infer missing values or completeness. Imports are scoped to the active cabinet, versioned and atomic; saved reports need an explicit rebuild. For forecast profit use business_profit.forecast: unlisted external expenses default to zero with disclosure, unconfirmed return recovery uses dated unit cost, user-entered actual values override estimates. Always label profit, margin and computed taxes as FORECAST; never claim tax payable or certified profit. For profit use business_profit: refresh reads sources; calculate uses saved finance without network."
            " Every new user chooses their own tax regime via get_business_settings.tax_regimes; no default."
            " Save confirmed period expenses, tax amounts and actual returned COGS through save_profit_inputs."
            " estimated_profit/estimated_tax are management reserves, never certified tax liabilities or final profit."
            " Direct SKU contribution excludes common costs; allocate only on explicit user selection."
            " financial_bridge in business_rnp and refreshed business_advertising separates statistics, signed financial recognition and supplementary WB billing dates. Use business_rnp assemble for a local rebuild; saved/export keep the stored version. Never add these overlapping views to the ledger or apply comparison_only to profit. Unknown WB deductions are not assumed advertising; inspect source completeness, classification, source_dates and snapshot_ids. A negative external aggregate is not proof of a native refund. Our bridge never calls MPSTATS. For a single-command native WB/Ozon business dashboard use business_dashboard: refresh collects/resumes, assemble uses saved native sources only, saved/export never fetch APIs. Continue in_progress within the active requested work; never start a background collector. The embedded UI and dashboard_path contain no third-party analytics. Use compare_previous for the equal prior period. For stock health, ABC and replenishment use business_inventory after saving business_rnp for the demand period. refresh reads current stock; assemble/saved/export are offline. Ask missing planning questions, store only user-confirmed exact SKU assumptions with save_settings; never guess daily demand, lead/safety days, pack size or incoming completeness. Current stock is not historical stock availability. FBW/FBO and FBS are separate; never pool discounted stock into the original. Export html gives an offline searchable dashboard. Before independent calculations read explain_business_methodology. Distinguish gross-sales,"
            " net-sales, orders and forecast DRR bases. Keep shared expenses at business level unless"
            " an allocation method is explicitly selected. Do not claim our models reproduce unverified MPSTATS rules."
            " Data collection is on demand only: no background refresh, scheduler, or automatic backfill."
            " business_report refresh fetches and saves only the requested period; saved/export use local data only."
            " business_expenses reads a signed financial ledger; pagination completeness is not economic completeness."
            " Check provisional, breakdown_complete and independent_reconciliation before using it."
            " Never add its components to source totals or add advertising statistics as extra billed costs."
            " For detailed advertising and SKU DRR use business_advertising; its Ozon jobs resume by saved UUID."
            " Check allocation_complete and metrics_by_scope; drr_direct is not total SKU DRR."
            " saved_with_shared_costs is a reconciled account report with confirmed shared costs, not a failed download. saved_with_component_differences preserves usable campaign totals and explicit SKU/hierarchy residuals; inspect allocation_complete and source_reconciliation before claiming full SKU DRR. Rounding compatibility is not a confirmed cause or permission to ignore a difference. Opposite residuals must be inspected using absolute differences, not only their net. "
            " WB search clusters are detail already inside campaign expenses; media expenses/price/budget are overlapping levels."
            " Inspect inactive_campaign_evidence and cluster_analysis; missing API counters remain unknown."
            " Before interpreting seller numbers use explain_marketplace_metrics for the exact "
            "market and operation_id. Never guess unknown fields. Confirm cabinet, period, "
            "date basis, currency, pagination completeness and source freshness. Distinguish "
            "ordered amounts, realized sales, accruals, payouts and profit. Unknown costs are "
            "not zero. Use check_financial_summary only with reconciled realized revenue and "
            "non-overlapping expenses; incomplete data must not produce a profit conclusion."
        ),
    )
    uri = "ui://marketplaces/product-rnp.html"
    gateway.tool(structured_output=True, meta={"ui": {"resourceUri": uri}},
                 annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                             openWorldHint=True))(get_product_rnp)
    for function in (explain_marketplace_metrics, check_financial_summary,
                     reconcile_marketplace_totals, get_ozon_finance_audit,get_ozon_advertising_details):
        gateway.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                        openWorldHint=function in (get_ozon_finance_audit,get_ozon_advertising_details)))(function)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=True,destructiveHint=False,
                 openWorldHint=False))(get_business_settings)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,
                 openWorldHint=False))(save_business_settings)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,
                 openWorldHint=True))(business_report)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,
                 openWorldHint=True))(business_expenses)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,
                 openWorldHint=True))(business_advertising)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=True))(business_profit)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=True))(business_rnp)
    dashboard_uri='ui://marketplaces/business-dashboard.html'
    gateway.tool(structured_output=True,meta={'ui':{'resourceUri':dashboard_uri}},annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=True))(business_dashboard)
    @gateway.resource(dashboard_uri,mime_type='text/html;profile=mcp-app')
    def business_dashboard_ui()->str:
        from readonly_mcp.dashboard_view import render_dashboard
        return render_dashboard()
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=True))(business_inventory)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=True))(ozon_product_identity)
    gateway.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False))(save_profit_inputs)
    gateway.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False))(business_import)
    gateway.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False))(business_valuation)
    for name,function in (('allocate_business_expense',allocate_expense),
                          ('calculate_business_pnl',calculate_pnl),
                          ('forecast_business_sales',forecast_sales),
                          ('explain_business_methodology',explain_business_methodology)):
        gateway.tool(name=name,annotations=ToolAnnotations(readOnlyHint=True,destructiveHint=False,
                     openWorldHint=False))(function)

    @gateway.resource(uri, mime_type="text/html;profile=mcp-app")
    def product_rnp_ui() -> str:
        return Path(__file__).with_name("rnp.html").read_text(encoding="utf-8")

    available = {
        **gateway._tool_manager._tools,
        **wb_mcp._tool_manager._tools,
        **ozon_mcp._tool_manager._tools,
        **ozon_perf_mcp._tool_manager._tools,
    }
    missing = READ_ONLY_TOOLS - available.keys()
    if missing:
        raise RuntimeError(f"Expected read-only tools are missing: {sorted(missing)}")
    gateway._tool_manager._tools.update(
        {name: available[name] for name in sorted(READ_ONLY_TOOLS)}
    )
    return gateway


def main() -> None:
    run_transport(build())


if __name__ == "__main__":
    main()
