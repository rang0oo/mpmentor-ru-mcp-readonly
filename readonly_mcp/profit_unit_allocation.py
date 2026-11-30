"""Whole-cabinet common-load allocation per gross sold unit, with exact residuals."""
from decimal import Decimal
from readonly_mcp.expense_ledger import number,ZERO
from readonly_mcp.rnp_economics import percent


POLICY='gross_sold_units_v1'


def allocate_by_units(amount,weights):
    total=number(amount)
    quantities={str(k):int(v) for k,v in weights.items()}
    if any(number(weights[k])<0 or number(weights[k])!=int(weights[k]) for k in weights):raise ValueError('Allocation units must be nonnegative integers')
    keys=sorted(quantities);denominator=sum(quantities.values())
    quantum=Decimal(1).scaleb(min(-2,total.as_tuple().exponent))
    if not total:return {k:str(ZERO.quantize(quantum)) for k in keys}
    if not denominator:raise ValueError('No sold units to allocate common load')
    ticks=int(abs(total)/quantum);parts={};remainders=[]
    for key in keys:
        whole,remainder=divmod(ticks*quantities[key],denominator);parts[key]=whole;remainders.append((remainder,key))
    residual=ticks-sum(parts.values())
    for _,key in sorted(remainders,key=lambda item:(-item[0],item[1]))[:residual]:parts[key]+=1
    sign=1 if total>=0 else -1
    return {k:str((parts[k]*quantum*sign).quantize(quantum)) for k in keys}


def allocate_forecast(report,forecast,inputs,lines):
    products=report['by_sku'];weights={sku:r['sold_units'] for sku,r in products.items()};units=sum(weights.values())
    allocation=dict(policy=POLICY,basis='gross financial sold units before returns; full cabinet before display filters',basis_units=units,
        status='needs_inputs',reconciled=False,common_load_per_unit=None,
        warning='ПРОГНОЗ распределения общих расходов на каждую проданную единицу. Это управленческая доля, не фактическая привязка расходов и налогов к SKU.')
    if forecast.get('profit') is None:
        return dict(allocation=allocation,by_sku={sku:dict(sku=sku,sold_units=weights[sku],profit=None,margin_percent=None,shared_load=None) for sku in products})
    external={sku:ZERO for sku in products};taxes={sku:ZERO for sku in products};shared_external=ZERO
    for row in inputs.get('expenses',[]):
        if row.get('sku') is None:shared_external+=number(row['amount'])
        else:external[row['sku']]+=number(row['amount'])
    if inputs.get('taxes_complete'):
        for row in inputs.get('taxes',[]):
            if row.get('sku') is not None:taxes[row['sku']]+=number(row['amount'])
    shared_tax=number(forecast['tax'])-sum(taxes.values(),ZERO)
    financial=number(report['shared']['marketplace_net'])
    loads=dict(financial=-financial,external=shared_external,tax=shared_tax)
    allocation['common_loads']={k:str(v) for k,v in loads.items()}
    if not units and any(loads.values()):
        allocation.update(status='needs_units',unallocated={k:str(v) for k,v in loads.items()})
        return dict(allocation=allocation,by_sku={sku:dict(sku=sku,sold_units=weights[sku],profit=None,margin_percent=None,shared_load=None) for sku in products})
    pieces={kind:allocate_by_units(value,weights) for kind,value in loads.items()}
    returns={sku:ZERO for sku in products};indexed={r['line_id']:r for r in lines if r['kind']=='return'}
    for app in forecast.get('return_applications',[]):returns[indexed[app['line_id']]['sku']]+=number(app['amount'])
    result={}
    for sku,row in products.items():
        revenue=number(row['revenue']);net=number(row['marketplace_net']);cogs=number(row['sold_cogs'])
        direct=net-cogs+returns[sku]-external[sku]-taxes[sku]
        common=sum((number(pieces[k][sku]) for k in loads),ZERO);profit=direct-common
        result[sku]=dict(sku=sku,sold_units=weights[sku],returned_units=row['returned_units'],revenue=str(revenue),
            direct_marketplace_net=str(net),sold_cogs=str(cogs),recovered_return_cogs=str(returns[sku]),direct_external_expenses=str(external[sku]),direct_taxes=str(taxes[sku]),
            direct_contribution=str(direct),shared_financial_load=pieces['financial'][sku],shared_external_load=pieces['external'][sku],shared_tax_load=pieces['tax'][sku],shared_load=str(common),
            profit=str(profit),margin_percent=percent(profit,revenue),profit_per_sold_unit=str(profit/weights[sku]) if weights[sku] else None,status='forecast')
    subtotal=sum((number(r['profit']) for r in result.values()),ZERO)
    if subtotal!=number(forecast['profit']):raise ValueError('Per-SKU forecast does not reconcile to cabinet profit')
    allocation.update(status='allocated',reconciled=True,common_load_per_unit=str(sum(loads.values(),ZERO)/units) if units else None,
        allocated_profit=str(subtotal),cabinet_profit=forecast['profit'],difference='0',unallocated={k:'0' for k in loads},rounding='largest remainder, stable SKU tie-break; exact source precision, at least kopecks')
    return dict(allocation=allocation,by_sku=result)
