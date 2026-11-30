"""Inventory view rebuilt from the exact verified dashboard inputs, before filters."""
from readonly_mcp.inventory_analysis import inventory_report
from readonly_mcp.inventory_settings import settings_context


def inventory_view(bundle,products,selected_skus=None):
    observed=bundle.stock_observed_to()
    if not observed:
        return dict(status='unavailable',products=[],reason='Нет датированного снимка остатков.')
    source=dict(bundle.stock)
    if source.get('quality',{}).get('primary_source_complete') is not True:
        source['rows']=[]
    source.update(observed_from=observed,observed_to=observed)
    planning={};planning_id=bundle.inventory.get('planning_snapshot_id')
    if planning_id:
        saved=bundle.store.snapshot_by_id(planning_id,settings_context(bundle.market,bundle.cabinet))
        if saved:planning=saved['payload']['settings']
    native=[]
    identities={r['sku']:r.get('identity',{}) for r in bundle.rnp.get('products',[])} if getattr(bundle,'rnp',None) else {}
    for row in products:
        native.append(dict(sku=row['sku'],article=row.get('article'),name=row.get('name'),identity=identities.get(row['sku'],{}),
            funnel=dict(ordered_units=row.get('ordered_units'),ordered_rub=row.get('ordered_amount')),
            profit=dict(revenue=row.get('net_revenue'),profit_after_shared=row.get('profit'))))
    result=inventory_report(bundle.market,bundle.cabinet,bundle.start,bundle.end,dict(products=native),source,planning)
    if selected_skus is not None:
        result['products']=[r for r in result['products'] if r['sku'] in selected_skus]
        result['questions']=[r for r in result['questions'] if r['sku'] in selected_skus]
    result.update(ranking_scope='whole_cabinet_before_filters',planning_snapshot_id=planning_id,
        source_snapshot_ids={k:v[0]['id'] for k,v in bundle.records.items()},
        reliability='calendar_estimate_no_availability_history',
        formulas=dict(calendar_daily_orders='ordered_units / calendar_days',days_cover='available_primary / calendar_daily_orders',
            recommended_units='ceil(max(0, daily_demand × (lead_days + review_days + safety_days) − available_primary − dated_incoming) / pack_size) × pack_size'))
    return result
