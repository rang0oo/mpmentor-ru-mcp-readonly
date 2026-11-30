"""Verify immutable user-input lineage and profit arithmetic before exposing values."""
import json
from datetime import timedelta
from decimal import Decimal,ROUND_HALF_UP
from readonly_mcp.dashboard_contract import SourceRef


def evidence(bundle):
    if hasattr(bundle,'_profit_evidence'):return bundle._profit_evidence
    p=bundle.profit;s=p.get('summary',{});refs=[];used={};valid=True
    missing=set(p.get('missing_inputs',[]));fin=bundle.finance_complete()
    pctx=bundle.records.get('profit',({},{}))[1]
    iid=p.get('profit_inputs_snapshot_id')
    inputs=bundle.store.snapshot_by_id(iid,{**pctx,'dataset':'profit_inputs_v1'}) if iid and pctx else None
    values=inputs['payload'] if inputs and inputs['payload'].get('source')=='user_chat' else {}
    def profile(identifier,kind,day,expected):
        if not identifier:return False
        row=used.get(identifier,[None])[0]
        if row is None:
            with bundle.store.connection() as db:
                row=db.execute('SELECT * FROM inputs WHERE id=? AND market=? AND cabinet=? AND kind=?',(identifier,bundle.market,bundle.cabinet,kind)).fetchone()
        if row and row['kind']!=kind:return False
        if not row:return False
        raw=json.loads(row['payload'])
        if raw.get('source')!='user_chat' or raw['effective_from']>day or any(raw.get(k)!=v for k,v in expected.items()):return False
        if identifier not in used:used[identifier]=[row,day,day]
        else:used[identifier][1]=min(used[identifier][1],day);used[identifier][2]=max(used[identifier][2],day)
        return True
    sales={r['line_id']:r for r in p.get('trade_lines',[]) if r['kind']=='sale' and 'line_id' in r}
    applications={r['line_id']:r for r in p.get('cost_applications',[])}
    cogs=Decimal(0);cost_ok=set(sales)==set(applications) and 'costs' not in missing and s.get('sold_cogs') is not None
    strict={r['sku'] for r in [*bundle.rnp.get('products',[]),*bundle.inventory.get('products',[])] if r.get('identity',{}).get('kind')=='discounted' or r.get('identity',{}).get('status')=='conflict'}
    cost_ok=cost_ok and strict<=set(p.get('cost_identity_strict_skus',[]))
    for key,app in applications.items():
        line=sales.get(key,{})
        okay=(line.get('sku'),line.get('quantity'),line.get('date'))==(app.get('sku'),app.get('quantity'),app.get('cost_date'))
        okay=okay and profile(app.get('input_revision_id'),'cost',app['cost_date'],dict(article=app['article'],amount=app['unit_cost'],effective_from=app['effective_from']))
        cost_ok=cost_ok and okay;cogs+=Decimal(app['unit_cost'])*app['quantity']
    cost_ok=cost_ok and Decimal(str(s.get('sold_cogs') or 0))==cogs
    recovery={r['line_id']:Decimal(r['amount']) for r in values.get('returns',[])}
    return_ids={r['line_id'] for r in p.get('trade_lines',[]) if r['kind']=='return' and 'line_id' in r}
    recovered=sum((recovery[k] for k in return_ids if k in recovery),Decimal(0))
    return_ok='return_recovery' not in missing and return_ids<=recovery.keys() and s.get('recovered_return_cogs') is not None and recovered==Decimal(s['recovered_return_cogs'])
    external=sum((Decimal(r['amount']) for r in values.get('expenses',[])),Decimal(0))
    taxes=sum((Decimal(r['amount']) for r in values.get('taxes',[])),Decimal(0))
    expense_ok=values.get('expenses_complete') is True and s.get('external_expenses') is not None and external==Decimal(s['external_expenses'])
    tax_ok=values.get('taxes_complete') is True and s.get('taxes') is not None and taxes==Decimal(s['taxes'])
    versions=p.get('tax_settings_by_date',{});tax_settings_ok=True;day=bundle.start
    while day<=bundle.end:
        key=str(day);tax=versions.get(key) or {}
        expected={k:tax.get(k) for k in ('regime','rate_percent','vat_percent','effective_from')}
        tax_settings_ok=profile(tax.get('input_revision_id'),'tax',key,expected) and tax_settings_ok
        day+=timedelta(days=1)
    if inputs and values:
        refs.append(SourceRef(source='local_user',market=bundle.market,cabinet=bundle.cabinet,record_type='snapshot',record_id=inputs['id'],dataset='profit_inputs_v1',date_from=str(bundle.start),date_to=str(bundle.end),date_basis='user_period_inputs',retrieved_at=inputs['retrieved_at'],role='assumption',user_confirmed=True))
    ledger=bundle.finance.get('summary',{});net=Decimal(ledger.get('signed_operations_total','0'))
    revenue=sum((Decimal(r.get('by_category',{}).get('sales','0')) for r in ledger.get('by_sku',{}).values()),Decimal(0))
    fin=fin and Decimal(str(s.get('marketplace_net') or 0))==net and Decimal(str(s.get('revenue') or 0))==revenue
    from readonly_mcp.profit_hierarchy import operating_result
    gross=revenue-cogs+recovered if fin and cost_ok and return_ok else None
    operating=operating_result(bundle.finance,values,gross) if bundle.finance else {'value':None,'classification_complete':False}
    before=net-cogs+recovered-external
    before_ok=fin and cost_ok and return_ok and expense_ok and s.get('profit_before_tax') is not None and Decimal(s['profit_before_tax'])==before
    profit_ok=before_ok and tax_ok and tax_settings_ok and not missing and s.get('profit') is not None and Decimal(s['profit'])==before-taxes
    estimate_ok=False
    if before_ok and tax_settings_ok and s.get('estimated_tax') is not None:
        settings=[v for v in versions.values() if v]
        keys={(v.get('regime'),v.get('rate_percent'),v.get('vat_percent')) for v in settings}
        if len(keys)==1:
            regime,rate,vat=next(iter(keys))
            if regime in ('income','income_minus_expenses') and vat is not None and Decimal(vat)==0 and rate is not None:
                reserve=(max(Decimal(0),revenue if regime=='income' else before)*Decimal(rate)/100).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                estimate_ok=Decimal(s['estimated_tax'])==reserve and s.get('estimated_profit') is not None and Decimal(s['estimated_profit'])==before-reserve
    from readonly_mcp.profit_forecast import verify_forecast
    forecast_ok=verify_forecast(p,values,profile,financial_ok=fin,cost_ok=cost_ok,tax_settings_ok=tax_settings_ok,ledger=ledger)
    for identifier,(row,first,last) in used.items():
        refs.append(SourceRef(source='local_user',market=bundle.market,cabinet=bundle.cabinet,record_type='input_revision',record_id=identifier,dataset='business_settings',date_from=first,date_to=last,date_basis='input_effective_date',retrieved_at=row['recorded_at'],role='assumption',user_confirmed=True))
    checks={k:'passed' if v else 'unknown' for k,v in dict(operating_classification_complete=expense_ok and operating['classification_complete'] and operating['value'] is not None and s.get('operating_profit') is not None and Decimal(s['operating_profit'])==operating['value'],source_complete=fin,financial_reconciled=fin,costs_complete=cost_ok,return_recovery_complete=return_ok,
        external_expenses_confirmed=expense_ok,taxes_confirmed=tax_ok,tax_settings_valid=tax_settings_ok,supported_tax_estimate=estimate_ok or forecast_ok,forecast_inputs_verified=estimate_ok or forecast_ok,no_duplicate_expenses=expense_ok,profit_confirmed=profit_ok).items()}
    bundle._profit_evidence=dict(checks=checks,refs=refs,profit_ok=profit_ok,forecast_ok=forecast_ok,gross=gross)
    return bundle._profit_evidence


def profit_value(bundle,spec,rows,filters):
    key={'operating_profit':'operating_profit','gross_profit':'gross_profit','net_profit':'profit','profit_before_tax':'profit_before_tax','sold_cogs':'sold_cogs','recovered_return_cogs':'recovered_return_cogs','external_expenses':'external_expenses','confirmed_taxes':'taxes','estimated_profit':'estimated_profit','estimated_tax_reserve':'estimated_tax','margin_percent':'margin_percent','allocated_sku_profit':'profit_after_shared'}[spec['id']]
    ev=evidence(bundle);checks=dict(ev['checks']);p=bundle.profit;s=p.get('summary',{});value=s.get(key)
    if spec['id'] in ('estimated_profit','estimated_tax_reserve') and ev.get('forecast_ok'):
        value=p['forecast']['profit' if spec['id']=='estimated_profit' else 'tax']
    if spec['id']=='gross_profit' and (value is None or ev['gross'] is None or Decimal(value)!=ev['gross']):value=None
    if spec['id']=='margin_percent':checks['denominator_positive']='passed' if s.get('revenue') is not None and Decimal(s['revenue'])>0 else 'unknown'
    if filters.active():
        selected={r['sku'] for r in rows};pnl=p.get('by_sku',{});allocation=p.get('allocation',{})
        actual=p.get('shared',{}).get('profit_effect') is not None and Decimal(str(p['shared']['profit_effect']))==0
        complete=actual or (allocation.get('status')!='missing_inputs' and allocation.get('unallocated') is not None and Decimal(allocation['unallocated'])==0 and allocation.get('method') not in (None,'at_business'))
        checks.update(shared_allocation_complete='passed' if complete else 'unknown',shared_allocation_actual='passed' if actual else 'unknown',allocation_policy_explicit='passed' if complete else 'unknown')
        if spec['id'] in ('net_profit','margin_percent','allocated_sku_profit'):
            values=[pnl.get(sku,{}).get('profit_after_shared') for sku in selected]
            value=str(sum((Decimal(v) for v in values),Decimal(0))) if values and all(v is not None for v in values) else None
            if spec['id']=='margin_percent' and value is not None:
                revenue=sum(Decimal(pnl.get(sku,{}).get('revenue','0')) for sku in selected)
                value=str(Decimal(value)/revenue*100) if revenue>0 else None
        else:value=None # Shared/local cost subtotals need their own verified allocation, not reweighting.
    if spec['id']=='allocated_sku_profit' and not filters.active():value=None
    required=list(spec['required_checks'])
    if filters.active() and spec['id'] in ('net_profit','profit_before_tax','margin_percent'):required+=['shared_allocation_complete','shared_allocation_actual']
    missing=[k for k in required if checks.get(k)!='passed']
    if value is None or missing:return dict(value=None,refs=[],checks=checks,missing=missing or ['verified_value'],reason='Нужны подтверждённые вводы или пересборка точных версий расчёта')
    return dict(value=str(value),refs=[bundle.ref('finance',spec['date_basis'][bundle.market]),*ev['refs']],checks=checks,missing=[],reason=None)
