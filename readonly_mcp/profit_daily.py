"""Financial recognition days from exact period operations, without invented allocations."""
from datetime import date, timedelta
from readonly_mcp.expense_ledger import number, ZERO


def daily_profit(finance, lines, report, inputs):
    """Keep sale-cost date distinct from ledger day; undated taxes stay at period scope."""
    unavailable = dict(status='unavailable', days=[], reason='daily_source_not_verified')
    try:
        return _daily_profit(finance, lines, report, inputs)
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return unavailable


def _daily_profit(finance, lines, report, inputs):
    ctx = finance['context']; summary = finance['summary']; period = report['summary']
    days = {}; day = date.fromisoformat(ctx['date_from'])
    while day <= date.fromisoformat(ctx['date_to']):
        days[str(day)] = dict(date=str(day), by_category={}, marketplace_net=ZERO,
            sold_units=0, returned_units=0, sold_cogs=ZERO, recovered_return_cogs=ZERO,
            external_expenses=ZERO, taxes=ZERO, operation_ids=[], trade_line_ids=[],
            cost_revision_ids=[], missing_inputs=[])
        day += timedelta(days=1)
    operations = finance['operations']; seen = {}; categories = {}; sku_totals = {}
    for op in operations:
        identity = op['operation_id']
        if identity in seen: raise ValueError('Duplicate financial operation')
        target = days[op['date']]; seen[identity] = op
        target['operation_ids'].append(identity)
        for entry in op['entries']:
            value = number(entry['signed_amount']); category = entry['category']
            target['by_category'][category] = target['by_category'].get(category, ZERO) + value
            categories[category] = categories.get(category, ZERO) + value
            sku = entry.get('sku')
            sku_totals[sku] = sku_totals.get(sku, ZERO) + value
            target['marketplace_net'] += value
    if sum((r['marketplace_net'] for r in days.values()), ZERO) != number(summary['signed_operations_total']):
        raise ValueError('Daily ledger total mismatch')
    for category in set(categories) | set(summary.get('by_category', categories)):
        if categories.get(category, ZERO) != number(summary.get('by_category', categories).get(category, ZERO)):
            raise ValueError('Daily category mismatch')
    for sku, row in summary['by_sku'].items():
        if sku_totals.get(sku, ZERO) != number(row['signed_amount']): raise ValueError('Daily SKU mismatch')
    if sku_totals.get(None, ZERO) != number(summary['unallocated']['signed_amount']):
        raise ValueError('Daily shared mismatch')
    applications = {r['line_id']: r for r in report['cost_applications']}
    recoveries = {r['line_id']: number(r['amount']) for r in inputs.get('returns', [])}
    line_ids = set(); covered = set()
    for line in lines:
        if line['line_id'] in line_ids: raise ValueError('Duplicate trade line')
        line_ids.add(line['line_id'])
        operation = seen[line['operation_id']]
        if line['ledger_date'] != operation['date']: raise ValueError('Trade date mismatch')
        target = days[line['ledger_date']]; target['trade_line_ids'].append(line['line_id'])
        covered.add((line['operation_id'], line['sku']))
        if line['kind'] == 'sale':
            target['sold_units'] += line['quantity']; applied = applications.get(line['line_id'])
            if applied is None: target['missing_inputs'].append('costs')
            else:
                if applied['quantity'] != line['quantity'] or applied['sku'] != line['sku'] or applied['cost_date'] != line['date']:
                    raise ValueError('Cost application mismatch')
                target['sold_cogs'] += number(applied['unit_cost']) * line['quantity']
                if applied.get('input_revision_id'): target['cost_revision_ids'].append(applied['input_revision_id'])
        else:
            target['returned_units'] += line['quantity']
            if line['line_id'] not in recoveries: target['missing_inputs'].append('return_recovery')
            else: target['recovered_return_cogs'] += recoveries[line['line_id']]
    for op in operations:
        for entry in op['entries']:
            if entry['category'] == 'sales' and number(entry['signed_amount']) and (op['operation_id'], entry.get('sku')) not in covered:
                days[op['date']]['missing_inputs'].append('trade_quantity_coverage')
    undated = dict(taxes=ZERO, estimated_tax=period.get('estimated_tax'))
    for kind, field in [('expenses', 'external_expenses'), ('taxes', 'taxes')]:
        ids = set()
        for row in inputs.get(kind, []):
            if row['id'] in ids: raise ValueError('Duplicate local input')
            ids.add(row['id']); amount = number(row['amount'])
            if field == 'taxes' and not row.get('date'): undated['taxes'] += amount
            else: days[row['date']][field] += amount
    undated_taxes = any(not r.get('date') for r in inputs.get('taxes', []))
    financial_ok = summary.get('independent_reconciliation') == 'matched' and summary.get('breakdown_complete') is True and summary.get('final_marketplace_total') is not None
    for row in days.values():
        row['revenue'] = row['by_category'].get('sales', ZERO)
        if 'trade_quantity_coverage' in row['missing_inputs']:
            row['sold_cogs'] = None; row['recovered_return_cogs'] = None
        if 'costs' in row['missing_inputs']: row['sold_cogs'] = None
        if 'return_recovery' in row['missing_inputs']: row['recovered_return_cogs'] = None
        if not financial_ok: row['missing_inputs'].append('financial_reconciliation')
        if not inputs.get('expenses_complete'):
            row['external_expenses'] = None; row['missing_inputs'].append('external_expense_confirmation')
        row['gross_profit'] = row['revenue'] - row['sold_cogs'] + row['recovered_return_cogs'] if financial_ok and row['sold_cogs'] is not None and row['recovered_return_cogs'] is not None else None
        row['profit_before_tax'] = row['marketplace_net'] - row['sold_cogs'] + row['recovered_return_cogs'] - row['external_expenses'] if financial_ok and not row['missing_inputs'] else None
        if not inputs.get('taxes_complete') or undated_taxes:
            row['taxes'] = None; row['missing_inputs'].append('tax_date' if undated_taxes else 'tax_amount_confirmation')
        row['profit'] = row['profit_before_tax'] - row['taxes'] if row['profit_before_tax'] is not None and row['taxes'] is not None and 'tax_settings' not in report['missing_inputs'] else None
        from readonly_mcp.profit_hierarchy import operating_result
        day_inputs={**inputs,'expenses':[e for e in inputs.get('expenses',[]) if e['date']==row['date']]}
        row['operating_profit']=operating_result({'summary':{'by_category':row['by_category']}},day_inputs,row['gross_profit'])['value'] if financial_ok else None
        row['estimated_profit'] = None  # Period reserve is nonlinear; never sum daily positive tax bases.
        row['margin_percent'] = row['profit'] / row['revenue'] * 100 if row['profit'] is not None and row['revenue'] > 0 else None
        row['missing_inputs'] = sorted(set(row['missing_inputs']))
        row['cost_revision_ids'] = sorted(set(row['cost_revision_ids']))
    reconciliation = {}
    for field in ['revenue','marketplace_net','sold_cogs','recovered_return_cogs','external_expenses','taxes','gross_profit','operating_profit','profit_before_tax','profit']:
        values = [r[field] for r in days.values()]; expected = period.get(field)
        if field == 'taxes' and undated_taxes:
            total = sum((number(r['amount']) for r in inputs.get('taxes', []) if r.get('date')), ZERO) + undated['taxes']
        else: total = sum(values, ZERO) if all(v is not None for v in values) else None
        matched = total == number(expected) if total is not None and expected is not None else None
        reconciliation[field] = dict(period=expected, daily_total=total, undated=undated['taxes'] if field=='taxes' else ZERO, matched=matched)
        if matched is False: raise ValueError('Daily P&L does not conserve period')
    return dict(status='reconciled' if all(r['profit'] is not None for r in days.values()) else 'partial',
        date_basis='rrDate' if ctx['market']=='wb' else 'accrual_date',
        cost_date_basis='saleDt' if ctx['market']=='wb' else 'accrual_date',
        days=list(days.values()), undated=undated, reconciliation=reconciliation,
        source_validation='inherited_from_reconciled_period' if financial_ok else 'unverified',
        formula='marketplace_net - sold_cogs + confirmed_return_recovery - external_expenses - confirmed_dated_taxes',
        warning='Дни признания финансов, не когорты заказов и не выплаты. Налоговый резерв периода не распределяется по дням.')
