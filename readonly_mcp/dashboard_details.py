"""Native advertising detail for the UI. Preserve source scopes and residuals."""
from copy import deepcopy
from readonly_mcp.dashboard_campaigns import campaign_details


def advertising_view(bundle):
    ad = bundle.ad; summary = ad.get('summary', {})
    if 'ad_raw' not in bundle.records or summary.get('control_complete') is not True:
        return dict(status='unavailable', campaigns=[], products=[], days=[], reason='Нет полного рекламного контроля')
    days = []
    for fragment in ad.get('fragments', []):
        for row in fragment.get('days', []):
            if not str(bundle.start) <= row.get('date', '') <= str(bundle.end):
                return dict(status='unavailable', campaigns=[], products=[], days=[], reason='Рекламные даты не прошли проверку')
            days.append({**deepcopy(row), 'campaign_id':fragment['campaign_id'], 'scope':fragment['scope']})
    return dict(status='reconciled' if summary.get('control_reconciliation_complete') else 'partial',
                allocation_complete=summary.get('allocation_complete') is True,
                campaigns=campaign_details(ad,bundle.start,bundle.end), products=deepcopy(ad.get('products', [])),
                days=days, summary=deepcopy(summary), source_snapshot_id=bundle.records['ad_raw'][0]['id'],
                warning=ad.get('warning', 'Прямые расходы не заменяют полные затраты SKU. Области атрибуции не складываются.'))
