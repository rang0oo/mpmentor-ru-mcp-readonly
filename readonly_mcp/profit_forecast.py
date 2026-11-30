"""Explicit management forecast. Assumptions never certify actual profit or tax."""
from decimal import Decimal,ROUND_HALF_UP
from readonly_mcp.expense_ledger import number,ZERO
from readonly_mcp.rnp_economics import percent

WARNING='ПРОГНОЗ прибыли и налогов. Не фактическая прибыль и не сумма налога к уплате.'


def forecast_profit(finance,lines,store,inputs,report,*,allow_unreconciled=False):
    context=finance['context'];summary=report['summary'];missing=[];assumptions=[];applications=[]
    warnings=[WARNING]
    if 'financial_reconciliation' in report['missing_inputs']:
        if allow_unreconciled and finance['summary'].get('breakdown_complete') and finance.get('pagination_complete'):
            warnings.append('Предварительные финансовые операции: независимая сверка источника ещё не завершена.')
        else:missing.append('financial_reconciliation')
    for key in ('costs','trade_quantity_coverage'):
        if key in report['missing_inputs']:missing.append(key)
    cogs=summary.get('sold_cogs');net=number(summary['marketplace_net']);revenue=number(summary['revenue'])
    expenses=sum((number(r['amount']) for r in inputs.get('expenses',[])),ZERO)
    if not inputs.get('expenses_complete'):
        assumptions.append('unlisted_external_expenses_zero')
        warnings.append('Неуказанные внешние расходы приняты равными 0 ₽; внесённые расходы учтены.')
    recovery={r['line_id']:number(r['amount']) for r in inputs.get('returns',[])}
    recovered=ZERO;cache={}
    strict=set(report.get('cost_identity_strict_skus',[]))
    for line in lines:
        if line['kind']!='return':continue
        identifier=line['line_id']
        if identifier in recovery:
            recovered+=recovery[identifier]
            applications.append(dict(line_id=identifier,kind='actual',amount=str(recovery[identifier])))
            continue
        day=line['date']
        if day not in cache:cache[day]=store.settings(context['market'],context['cabinet'],day)
        costs=cache[day]['costs'];candidates=[v for v in costs.values() if v.get('sku')==line['sku']]
        cost=candidates[0] if len(candidates)==1 else None
        if not candidates and line.get('article') and line['sku'] not in strict:
            candidate=costs.get(line['article'])
            if candidate and candidate.get('sku') in (None,line['sku']):cost=candidate
        if cost is None:
            missing.append('return_unit_cost:'+line['sku']);continue
        amount=number(cost['amount'])*line['quantity'];recovered+=amount
        applications.append(dict(line_id=identifier,kind='estimated_unit_cost',sku=line['sku'],quantity=line['quantity'],cost_date=day,amount=str(amount),unit_cost=cost['amount'],input_revision_id=cost.get('input_revision_id'),cost_sku=cost.get('sku'),article=cost['article'],effective_from=cost['effective_from']))
    if any(a['kind']=='estimated_unit_cost' for a in applications):
        assumptions.append('return_recovery_at_dated_unit_cost')
        warnings.append('Возвраты оценены по себестоимости единицы на дату возврата. Фактическое восстановление и первоначальная стоимость продажи могут отличаться.')
    before=None if missing or cogs is None else net-number(cogs)+recovered-expenses
    tax=None;tax_method=None;regime=None
    versions=report.get('tax_settings_by_date',{});profiles=list(versions.values())
    if inputs.get('taxes_complete') is True:
        tax=sum((number(r['amount']) for r in inputs.get('taxes',[])),ZERO);tax_method='confirmed_period_amounts'
    elif inputs.get('taxes'):
        missing.append('partial_tax_amounts_need_confirmation')
    elif not profiles or any(p is None for p in profiles):missing.append('tax_settings')
    else:
        unique={(p.get('regime'),p.get('rate_percent'),p.get('vat_percent')) for p in profiles}
        if len(unique)!=1:missing.append('changing_tax_settings')
        else:
            regime,rate,vat=next(iter(unique))
            if regime not in ('income','income_minus_expenses'):
                missing.append('tax_model_requires_explicit_base_or_period_amount')
                warnings.append('Для ОСНО, патента или ручного режима нужна явная модель/сумма периода; процент не подставляется автоматически.')
            elif vat is None or number(vat)!=0:missing.append('vat_model_requires_inputs')
            elif rate is None:missing.append('tax_rate')
            elif before is not None:
                base=revenue if regime=='income' else before
                tax=(max(ZERO,base)*number(rate)/100).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                tax_method='USN_revenue_rate' if regime=='income' else 'USN_management_income_minus_expenses_rate'
                assumptions.append('management_accrual_tax_base')
                warnings.append('Налоговый прогноз по управленческим начислениям и указанной ставке: кассовые даты, допустимость расходов, взносы, убытки и годовой минимальный налог отдельно не подтверждены. Годовой минимум не начисляется заново за каждую неделю.')
    profit=before-tax if before is not None and tax is not None and not missing else None
    result=dict(status='forecast' if profit is not None else 'needs_inputs',profit=str(profit) if profit is not None else None,
        margin_percent=percent(profit,revenue),tax=str(tax) if tax is not None else None,tax_method=tax_method,tax_regime=regime,
        profit_before_tax=str(before) if before is not None else None,external_expenses=str(expenses),recovered_return_cogs=str(recovered),
        sold_cogs=cogs,revenue=str(revenue),marketplace_net=str(net),assumptions=assumptions,warnings=warnings,missing_inputs=sorted(set(missing)),return_applications=applications,
        formula='marketplace_net − sold_cogs + actual_or_estimated_return_recovery − entered_external_expenses − actual_or_forecast_taxes',
        external_expense_entry='Укажите в чате площадку, период, дату, сумму, описание и при необходимости SKU; либо business_import kind=expenses из CSV/XLSX. Расходы площадки повторно не вносить.')

    from readonly_mcp.profit_unit_allocation import allocate_forecast
    result.update(allocate_forecast(report,result,inputs,lines))
    return result


def verify_forecast(report,values,profile,*,financial_ok,cost_ok,tax_settings_ok,ledger=None):
    """Recheck frozen cost revisions and arithmetic; never trust a saved forecast label."""
    f=report.get('forecast',{})
    if not (financial_ok and cost_ok and tax_settings_ok and f.get('status')=='forecast' and not f.get('missing_inputs') and WARNING in f.get('warnings',[])):return False
    try:
        lines={r['line_id']:r for r in report['trade_lines'] if r['kind']=='return'}
        apps={a['line_id']:a for a in f['return_applications']}
        if len(apps)!=len(f['return_applications']) or set(apps)!=set(lines):return False
        actual={r['line_id']:number(r['amount']) for r in values.get('returns',[])};recovered=ZERO
        for key,line in lines.items():
            app=apps[key];amount=number(app['amount'])
            if key in actual:
                if app['kind']!='actual' or amount!=actual[key]:return False
            else:
                if app['kind']!='estimated_unit_cost' or (app['sku'],app['quantity'],app['cost_date'])!=(line['sku'],line['quantity'],line['date']):return False
                expected=dict(article=app['article'],amount=app['unit_cost'],effective_from=app['effective_from'])
                if app.get('cost_sku') is not None:expected['sku']=app['cost_sku']
                if line['sku'] in report.get('cost_identity_strict_skus',[]) and app.get('cost_sku')!=line['sku']:return False
                if not profile(app.get('input_revision_id'),'cost',line['date'],expected) or amount!=number(app['unit_cost'])*line['quantity']:return False
                if 'return_recovery_at_dated_unit_cost' not in f['assumptions']:return False
            recovered+=amount
        external=sum((number(r['amount']) for r in values.get('expenses',[])),ZERO)
        if not values.get('expenses_complete') and 'unlisted_external_expenses_zero' not in f['assumptions']:return False
        s=report['summary'];before=number(s['marketplace_net'])-number(s['sold_cogs'])+recovered-external
        tax=number(f['tax'])
        if values.get('taxes_complete'):
            expected_tax=sum((number(r['amount']) for r in values.get('taxes',[])),ZERO)
            if f['tax_method']!='confirmed_period_amounts':return False
        else:
            if values.get('taxes'):return False
            profiles=list(report['tax_settings_by_date'].values())
            keys={(r['regime'],r['rate_percent'],r['vat_percent']) for r in profiles if r}
            if len(keys)!=1 or any(r is None for r in profiles):return False
            regime,rate,vat=next(iter(keys))
            if regime not in ('income','income_minus_expenses') or number(vat)!=0:return False
            expected_method='USN_revenue_rate' if regime=='income' else 'USN_management_income_minus_expenses_rate'
            if f['tax_method']!=expected_method or 'management_accrual_tax_base' not in f['assumptions']:return False
            base=number(s['revenue']) if regime=='income' else before
            expected_tax=(max(ZERO,base)*number(rate)/100).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
        profit=before-tax
        arithmetic_ok=number(f['revenue'])==number(s['revenue']) and number(f['marketplace_net'])==number(s['marketplace_net']) and number(f['sold_cogs'])==number(s['sold_cogs']) and tax==expected_tax and number(f['external_expenses'])==external and number(f['recovered_return_cogs'])==recovered and number(f['profit_before_tax'])==before and number(f['profit'])==profit and f['margin_percent']==percent(profit,number(s['revenue']))
        if not arithmetic_ok:return False
        if 'allocation' not in f:return True  # Older cabinet-only forecasts have no SKU allocation.
        if ledger is None:return False
        if number(report['shared']['marketplace_net'])!=number(ledger['unallocated']['signed_amount']):return False
        financial=ledger['by_sku'];rows=report['by_sku']
        if set(financial)-set(rows):return False
        for sku,row in rows.items():
            original=financial.get(sku,{})
            if number(row['marketplace_net'])!=number(original.get('signed_amount','0')) or number(row['revenue'])!=number(original.get('by_category',{}).get('sales','0')):return False
            sales=[line for line in report['trade_lines'] if line['sku']==sku and line['kind']=='sale']
            cost=sum((number(a['unit_cost'])*a['quantity'] for a in report['cost_applications'] if a['sku']==sku),ZERO)
            returned=sum(line['quantity'] for line in report['trade_lines'] if line['sku']==sku and line['kind']=='return')
            if row['sold_units']!=sum(line['quantity'] for line in sales) or row['returned_units']!=returned or number(row['sold_cogs'])!=cost:return False
        from readonly_mcp.profit_unit_allocation import allocate_forecast
        expected=allocate_forecast(report,f,values,report['trade_lines'])
        return f['by_sku']==expected['by_sku'] and f['allocation']==expected['allocation']
    except (KeyError,TypeError,ValueError,ArithmeticError):return False
