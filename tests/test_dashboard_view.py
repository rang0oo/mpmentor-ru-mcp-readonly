from readonly_mcp.dashboard_view import render_dashboard


def test_dashboard_view_is_offline_and_escapes_embedded_source_text():
 report={'status':'saved_partial','view':{'markets':{'ozon':{'cabinet':'</script><script>bad()</script>','current':{'metrics':[],'products':[]}}},'period':{'date_from':'2026-11-16','date_to':'2026-11-22'}}}
 page=render_dashboard(report)
 assert '</script><script>bad()</script>' not in page
 assert 'ui/notifications/tool-result' in page
 assert "connect-src 'none'" in page
 assert 'https://' not in page
 assert 'aria-live' in page
 assert 'id="sections"' in page
 assert 'id="campaign-rows"' in page
 assert 'id="apply-report"' in page
 assert '/*DASHBOARD_INTERACTIONS*/' not in page
 assert "method:'tools/call'" in page
 assert "action:'assemble'" in page
 assert 'id="view-alerts"' in page
 assert 'dashboard-alert-settings' in page
 assert '/*DASHBOARD_ALERT_UI*/' not in page
 assert 'id="reference-summary"' in page
 assert 'id="matrix-table"' in page
 assert '/*DASHBOARD_REFERENCE*/' not in page
 assert 'sticky' in page

 assert 'reference-valuation' in page
 assert 'Чистые активы по реестру' in page

 assert 'ПРОГНОЗ полной прибыли' in page
 assert 'Где указать внешние расходы' in page
