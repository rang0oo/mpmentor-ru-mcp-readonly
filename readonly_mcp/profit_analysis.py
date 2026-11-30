"""Management P&L from reconciled ledgers and explicit, dated business inputs."""
from datetime import date,timedelta
from decimal import Decimal,ROUND_HALF_UP
from readonly_mcp.expense_ledger import number,money,ZERO
from readonly_mcp.rnp_economics import percent
from readonly_mcp.methodology import allocate_expense


def trade_lines(market,rows,articles=None):
    lines=[];seen=set();articles=articles or {}
    for row in rows:
        if market=='wb':
            if row['sellerOperName'] not in ('Продажа','Возврат'):continue
            products=[dict(sku=row['nmId'],quantity=row['quantity'],article=row['vendorCode'],
                kind='return' if row['sellerOperName']=='Возврат' else 'sale')]
            identifier=f"{row['reportId']}:{row['reportType']}:{row['rrdId']}"
            day=row.get('saleDt',row['rrDate'])[:10]
        else:
            products=[];identifier=str(row['accrual_id']);day=row['date'][:10]
            for product in (row.get('posting') or {}).get('products',[]):
                commission=product.get('commission')
                if commission is None:continue
                sale=money(commission['sale_amount'])
                if sale==0 and number(product['quantity']):
                    raise ValueError('Zero-priced Ozon trade direction requires confirmation')
                products.append(dict(sku=product['sku'],quantity=product['quantity'],
                    article=articles.get(str(product['sku'])),kind='sale' if sale>0 else 'return'))
        date.fromisoformat(day)
        for index,product in enumerate(products):
            quantity=number(product['quantity'])
            if quantity<=0 or quantity!=quantity.to_integral_value():raise ValueError('Invalid trade quantity')
            sku=str(product['sku'])
            if sku in ('','0','None'):raise ValueError('Trade without product identity')
            key=f'{identifier}:{sku}' if market=='wb' else f'{identifier}:{index}:{sku}'
            if key in seen:raise ValueError('Duplicate trade line')
            seen.add(key)
            lines.append(dict(line_id=key,sku=sku,article=product['article'],date=day,
                quantity=int(quantity),kind=product['kind'],operation_id=identifier,
                ledger_date=(row['rrDate'] if market=='wb' else row['date'])[:10]))
    return lines


def serialized(value):
    if isinstance(value,Decimal):return str(value)
    if isinstance(value,dict):return {k:serialized(v) for k,v in value.items()}
    if isinstance(value,list):return [serialized(v) for v in value]
    return value


def calculate_profit(finance,lines,store,inputs,allocation_method='at_business'):
    if allocation_method not in ('at_business','by_revenue','by_units'):raise ValueError('Unsupported shared allocation')
    context=finance['context'];market=context['market'];cabinet=context['cabinet'];summary=finance['summary']
    strict_cost_skus=set()
    if market=='ozon':
        from readonly_mcp.ozon_identity import IdentityRegistry
        strict_cost_skus={sku for sku,r in IdentityRegistry(store,cabinet).load().items() if r.get('kind')=='discounted' or r.get('status')=='conflict'}
    missing=[];questions=[];cache={};cost_applications=[]
    def settings(day):
        if day not in cache:cache[day]=store.settings(market,cabinet,day)
        return cache[day]
    def bucket(sku):
        return products.setdefault(sku,dict(revenue=ZERO,marketplace_net=ZERO,sold_cogs=ZERO,
            recovered_return_cogs=ZERO,external_expenses=ZERO,taxes=ZERO,sold_units=0,returned_units=0,
            cost_complete=True,return_complete=True))
    products={}
    for sku,row in summary['by_sku'].items():
        target=bucket(sku);target['revenue']=number(row['by_category'].get('sales','0'))
        target['marketplace_net']=number(row['signed_amount'])
    covered={line['sku'] for line in lines}
    for sku,target in products.items():
        if target['revenue'] and sku not in covered:
            target['cost_complete']=False
            missing.append('trade_quantity_coverage')
            questions.append(dict(kind='trade_quantity',sku=sku,question='Не найдены исходные количества продаж/возвратов; обновите полный финансовый источник.'))
    financial_ok=summary.get('final_marketplace_total') is not None and summary.get('independent_reconciliation')=='matched' and summary.get('breakdown_complete') is True
    if not financial_ok:missing.append('financial_reconciliation')
    recovery={r['line_id']:number(r['amount']) for r in inputs.get('returns',[])}
    return_ids={r['line_id'] for r in lines if r['kind']=='return'}
    if recovery.keys()-return_ids:raise ValueError('Recovery references an unknown return line')
    for line in lines:
        sku=line['sku'];target=bucket(sku);quantity=line['quantity']
        if line['kind']=='return':
            target['returned_units']+=quantity
            if line['line_id'] not in recovery:
                target['return_complete']=False
                questions.append({**line,'kind':'return_recovery',
                    'question':'Укажите фактическую восстановленную себестоимость всей строки возврата; 0 — если не восстановлена.'})
            else:target['recovered_return_cogs']+=recovery[line['line_id']]
            continue
        target['sold_units']+=quantity
        costs=settings(line['date'])['costs']
        candidates=[r for r in costs.values() if r.get('sku')==sku]
        cost=candidates[0] if len(candidates)==1 else None
        if not candidates and line.get('article') and sku not in strict_cost_skus:
            candidate=costs.get(line['article'])
            if candidate and candidate.get('sku') in (None,sku):cost=candidate
        if cost is None:
            target['cost_complete']=False
            questions.append({**line,'kind':'cost','question':'Укажите себестоимость единицы и дату начала действия; сохраните точный SKU.'})
        else:
            target['sold_cogs']+=number(cost['amount'])*quantity
            cost_applications.append(dict(line_id=line['line_id'],sku=sku,quantity=quantity,
                cost_date=line['date'],unit_cost=cost['amount'],effective_from=cost['effective_from'],article=cost['article'],input_revision_id=cost.get('input_revision_id')))
    shared=dict(marketplace_net=number(summary['unallocated']['signed_amount']),external_expenses=ZERO,taxes=ZERO)
    for kind,destination in (('expenses','external_expenses'),('taxes','taxes')):
        for row in inputs.get(kind,[]):
            target=shared if row.get('sku') is None else bucket(row['sku'])
            target[destination]+=number(row['amount'])
    if any(not p['cost_complete'] for p in products.values()):missing.append('costs')
    if any(not p['return_complete'] for p in products.values()):missing.append('return_recovery')
    if not inputs.get('expenses_complete'):
        missing.append('external_expense_confirmation')
        questions.append(dict(kind='external_expenses',question='В прогнозе неуказанные внешние расходы считаются 0 ₽. Расходы можно внести в чат или CSV/XLSX; полнота нужна отдельно для подтверждённой прибыли.'))
    taxes_complete=inputs.get('taxes_complete') is True
    if not taxes_complete:
        missing.append('tax_amount_confirmation')
        questions.append(dict(kind='tax_amount',question='Для окончательного расчёта подтвердите начисленный налоговый расход периода, включая НДС. Для оперативного отчёта доступен отдельно помеченный расчётный резерв.'))
    day=date.fromisoformat(context['date_from']);end=date.fromisoformat(context['date_to']);tax_versions={}
    while day<=end:
        tax=settings(str(day))['tax'];tax_versions[str(day)]=tax
        if tax is None or (not taxes_complete and (tax.get('vat_percent') is None or (tax['regime'] in ('income','income_minus_expenses') and tax.get('rate_percent') is None))):
            if 'tax_settings' not in missing:missing.append('tax_settings')
        day+=timedelta(days=1)
    if 'tax_settings' in missing:
        questions.append(dict(kind='tax_settings',question='Выберите свой налоговый режим, ставку, НДС и дату начала действия через save_business_settings. Значений по умолчанию нет.'))
    revenue=sum((p['revenue'] for p in products.values()),ZERO)
    cogs=None if 'costs' in missing else sum((p['sold_cogs'] for p in products.values()),ZERO)
    recovered=None if 'return_recovery' in missing else sum((p['recovered_return_cogs'] for p in products.values()),ZERO)
    external=shared['external_expenses']+sum((p['external_expenses'] for p in products.values()),ZERO)
    taxes=shared['taxes']+sum((p['taxes'] for p in products.values()),ZERO)
    net=sum((p['marketplace_net'] for p in products.values()),ZERO)+shared['marketplace_net']
    if net!=number(summary['signed_operations_total']):raise ValueError('Financial scope conservation failed')
    before_tax=None if any(k in missing for k in ('financial_reconciliation','costs','return_recovery','external_expense_confirmation','trade_quantity_coverage')) else net-cogs+recovered-external
    profit=before_tax-taxes if before_tax is not None and not missing else None
    estimated_tax=None;estimated_profit=None
    versions={str(tax) for tax in tax_versions.values()}
    if before_tax is not None and not taxes_complete and not inputs.get('taxes') and len(versions)==1 and 'tax_settings' not in missing:
        tax=next(iter(tax_versions.values()))
        if number(tax['vat_percent'])==0 and tax['regime'] in ('income','income_minus_expenses'):
            base=revenue if tax['regime']=='income' else before_tax
            estimated_tax=(max(ZERO,base)*number(tax['rate_percent'])/100).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            estimated_profit=before_tax-estimated_tax
    for row in products.values():
        direct=row['marketplace_net']-row['sold_cogs']+row['recovered_return_cogs']-row['external_expenses']-row['taxes']
        row['direct_profit_before_shared']=direct if financial_ok and row['cost_complete'] and row['return_complete'] and inputs.get('expenses_complete') and taxes_complete and 'tax_settings' not in missing else None
        # Pretax contribution remains useful before the tax confirmation arrives.
        row['contribution_before_tax_and_shared']=direct+row['taxes'] if financial_ok and row['cost_complete'] and row['return_complete'] and inputs.get('expenses_complete') else None
        row['profit_after_shared']=None
    shared['profit_effect']=shared['marketplace_net']-shared['external_expenses']-shared['taxes']
    conserved=None
    if profit is not None:
        conserved=sum((r['direct_profit_before_shared'] for r in products.values()),ZERO)+shared['profit_effect']==profit
        if not conserved:raise ValueError('Profit conservation failed')
        if shared['profit_effect']==0:
            for row in products.values():row['profit_after_shared']=row['direct_profit_before_shared']
    weights={sku:(row['revenue'] if allocation_method=='by_revenue' else
        Decimal(row['sold_units']-row['returned_units'])) for sku,row in products.items()}
    allocation=allocate_expense(str(shared['profit_effect']),
        {sku:str(value) if value>=0 else None for sku,value in weights.items()},allocation_method)
    if profit is not None and allocation_method!='at_business' and number(allocation['unallocated'])==0:
        for sku,row in products.items():
            row['profit_after_shared']=row['direct_profit_before_shared']+number(allocation['allocated'].get(sku,'0'))
        if sum((row['profit_after_shared'] for row in products.values()),ZERO)!=profit:
            raise ValueError('Allocated profit conservation failed')
    for row in products.values():
        row['margin_percent_after_shared']=percent(row['profit_after_shared'],row['revenue'])
        if not row['cost_complete']:row['sold_cogs']=None
        if not row['return_complete']:row['recovered_return_cogs']=None
    for row in [*products.values(),shared]:
        if not inputs.get('expenses_complete'):row['external_expenses']=None
        if not taxes_complete:row['taxes']=None
    if not inputs.get('expenses_complete') or not taxes_complete:
        shared['profit_effect']=None
        allocation=dict(method=allocation_method,estimated=False,status='missing_inputs',allocated={},unallocated=None)
    # One question per missing SKU/date is enough; all return lines remain individually traceable.
    unique={}
    for q in questions:
        key=(q['kind'],q.get('sku'),q.get('date')) if q['kind']=='cost' else (q['kind'],q.get('line_id'))
        unique.setdefault(key,q)
    from readonly_mcp.profit_hierarchy import operating_result
    gross = revenue-cogs+recovered if financial_ok and cogs is not None and recovered is not None else None
    operating = operating_result(finance,inputs,gross)
    report = dict(status='calculated' if profit is not None else ('estimated' if estimated_profit is not None else 'needs_inputs'),methodology_version='profit_v2',
        operating_classification=operating,summary=dict(operating_profit=operating['value'],gross_profit=gross,revenue=revenue,marketplace_net=net,sold_cogs=cogs,recovered_return_cogs=recovered,
            external_expenses=external if inputs.get('expenses_complete') else None,taxes=taxes if taxes_complete else None,
            profit_before_tax=before_tax,profit=profit,margin_percent=percent(profit,revenue),
            estimated_tax=estimated_tax,estimated_profit=estimated_profit,conservation_verified=conserved),
        cost_identity_strict_skus=sorted(strict_cost_skus),by_sku=products,shared=shared,allocation=allocation,cost_applications=cost_applications,missing_inputs=missing,questions=list(unique.values()),tax_settings_by_date=tax_versions,
        tax_estimate_warning='Управленческий резерв, не налог к уплате: налоговые даты, допустимость расходов, годовой минимум, убытки и вычеты требуют отдельного подтверждения. При смене режима/НДС автоматический резерв не вычисляется.',
        formula='reconciled_marketplace_net - sold_cogs + confirmed_return_recovery - external_expenses - confirmed_taxes',
        shared_policy=allocation_method)
    from readonly_mcp.profit_forecast import forecast_profit
    report['forecast']=forecast_profit(finance,lines,store,inputs,report)
    from readonly_mcp.profit_daily import daily_profit
    report['daily'] = daily_profit(finance,lines,report,inputs)
    return serialized(report)
