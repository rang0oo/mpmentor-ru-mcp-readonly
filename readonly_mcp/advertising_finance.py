"""Non-additive advertising views: source statistics, ledger accruals and billing dates."""
import re
from collections import defaultdict
from datetime import date,timedelta
from readonly_mcp.expense_ledger import number,ZERO
from readonly_mcp.wb_advertising_details import msk_date

FIELDS=('market','cabinet','date_from','date_to','currency')
WB_PROMOTION=re.compile(r'Оказание услуг «WB Продвижение», документ №\d+')


def source_days(advertising,raw):
    days=defaultdict(lambda:ZERO);context=advertising['context'];complete=False
    def add(stamp,value):
        date.fromisoformat(stamp)
        if not context['date_from']<=stamp<=context['date_to']:raise ValueError('Advertising daily date outside bridge period')
        days[stamp]+=number(value)
    if raw is not None:
        if context['market']=='wb' and isinstance(raw.get('stats'),list):
            complete=True
            for campaign in raw['stats']:
                for day in campaign['days']:
                    if day.get('sum') is None:complete=False
                    else:add(day['date'][:10],day['sum'])
            media=raw.get('media',{})
            complete &= media.get('complete') is True
            for fragment in media.get('fragments',[]):
                for day in fragment.get('days',[]):add(day['date'],day['expense_rub'])
        elif context['market']=='ozon' and isinstance(raw.get('control_days'),list):
            complete=raw.get('control_complete') is True;seen=set()
            for row in raw['control_days']:
                key=(row['date'],row['campaign_id'])
                if key in seen:raise ValueError('Duplicate advertising daily control')
                seen.add(key);add(row['date'],row['expense_rub'])
    return days,bool(complete)


def billing_view(advertising,raw):
    context=advertising['context'];source=advertising.get('source',{})
    empty=dict(status='unavailable',expense_rub=None,days={},lines=[],added_to_financial_expenses=False,
        date_basis='WB updTime converted to MSK; separate billing view, not bank payments')
    if context['market']!='wb':return {**empty,'status':'not_applicable','date_basis':None}
    if raw is None or source.get('billing_status')!='read_separately_not_added':return empty
    days=defaultdict(lambda:ZERO);lines=[];seen=set()
    for row in raw.get('billing_history',[]):
        if row.get('currency')!='RUB' or row.get('updNum') is None:return empty
        stamp=str(msk_date(row['updTime']))
        if not context['date_from']<=stamp<=context['date_to']:continue
        identity=(str(row['updNum']),str(row['advertId']),row['updTime'])
        if identity in seen:raise ValueError('Duplicate advertising billing identity')
        seen.add(identity);value=number(row['updSum']);days[stamp]+=value
        lines.append(dict(source_id=str(row['updNum']),campaign_id=str(row['advertId']),recognition_date=stamp,
            source_timestamp=row['updTime'],expense_rub=str(value),source_field='updSum'))
    total=sum(days.values(),ZERO)
    if source.get('billed_expense_rub') is None or total!=number(source['billed_expense_rub']):return empty
    return dict(**{k:v for k,v in empty.items() if k not in ('status','expense_rub','days','lines')},
        status='available',expense_rub=str(total),days={k:str(v) for k,v in days.items()},lines=lines)


def build_bridge(advertising,financial,raw_finance,raw_advertising=None):
    context=advertising['context'];ad=advertising.get('summary',{})
    known_stats=ad.get('known_expense_rub',ad.get('expense_rub'))
    stats=number(ad['expense_rub']) if ad.get('expense_rub') is not None and ad.get('control_complete') and ad.get('control_reconciliation_complete') else None
    result=dict(status='needs_financial_source',context={k:context[k] for k in FIELDS},
        summary=dict(known_statistics_advertising_rub=str(number(known_stats)) if known_stats is not None else None,
            statistics_source_confirmed=stats is not None,statistics_advertising_rub=str(stats) if stats is not None else None,
            financial_advertising_rub=None,known_financial_advertising_rub=None,financial_minus_statistics_rub=None,
            unexplained_difference_rub=None,difference_cause_confirmed=False,known_financial_gross_charges_rub=None,
            known_financial_credits_or_corrections_rub=None,
            statistics_component_difference_rub=ad.get('reported_component_difference_rub'),
            statistics_confirmed_shared_expense_rub=ad.get('confirmed_shared_expense_rub'),
            statistics_unmatched_expense_rub=ad.get('unmatched_expense_rub')),
        comparison_only=dict(original_marketplace_net=None,marketplace_net_on_statistics_basis=None,applied_to_profit=False),
        financial_lines=[],unclassified_deductions=[],daily=[],
        warning='Представления пересекаются: статистика, финансовые начисления и история списаний не складываются. Разница дат не доказывает ошибку или возврат. Альтернативный остаток — до себестоимости, налогов и внешних расходов; не прибыль и не банковский перевод.')
    if financial is None:return result
    fc=financial['context'];market=context['market']
    if any(fc.get(k)!=context[k] for k in FIELDS) or context['currency']!='RUB':raise ValueError('Advertising financial bridge context mismatch')
    if context.get('date_basis')!='advertising_statistics_MSK' or fc.get('date_basis')!=('rrDate' if market=='wb' else 'accrual_date'):
        raise ValueError('Advertising financial bridge date basis mismatch')
    if raw_finance is None:result['status']='needs_financial_raw';return result
    source={}
    for row in raw_finance['rows']:
        key=f"{row['reportId']}:{row['reportType']}:{row['rrdId']}" if market=='wb' else str(row['accrual_id'])
        if key in source:raise ValueError('Duplicate financial source identity in bridge')
        source[key]=row
    operations=financial['operations'];ids=[op['operation_id'] for op in operations]
    if len(set(ids))!=len(ids) or set(ids)!=source.keys():raise ValueError('Financial source identity coverage mismatch')
    known=ZERO;unknown=ZERO;unknown_absolute=ZERO;ledger_total=ZERO;days=defaultdict(lambda:ZERO);category_days=defaultdict(lambda:ZERO);types=defaultdict(lambda:ZERO)
    for op in operations:
        stamp=op['date'];date.fromisoformat(stamp)
        raw=source[op['operation_id']];raw_date=raw['rrDate' if market=='wb' else 'date'][:10]
        if stamp!=raw_date or not context['date_from']<=stamp<=context['date_to']:raise ValueError('Financial bridge date outside scope')
        for index,entry in enumerate(op['entries']):
            value=number(entry['signed_amount']);ledger_total+=value;category_days[(stamp,entry['category'])]+=value
            if entry['category']!=('deductions' if market=='wb' else 'advertising'):continue
            expense=-value
            line=dict(source_id=op['operation_id'],entry_index=index,recognition_date=stamp,date_basis=fc['date_basis'],
                source_field=entry['source_field'],signed_ledger_amount=str(value),expense_rub=str(expense),sku=entry.get('sku'),
                effect='charge' if expense>0 else 'credit_or_correction')
            if market=='wb':
                description=raw.get('bonusTypeName') or '';line['reference']=description
                if value!=-number(raw['deduction']):raise ValueError('WB deduction does not match raw source')
                if not WB_PROMOTION.fullmatch(description):
                    result['unclassified_deductions'].append(line);unknown+=expense;unknown_absolute+=abs(expense);continue
                kind='WB Продвижение'
            else:kind=entry['source_field'].split(':')[-1]
            line['type']=kind;result['financial_lines'].append(line);known+=expense;days[stamp]+=expense;types[kind]+=expense
    summary=financial['summary']
    if ledger_total!=number(summary['signed_operations_total']):raise ValueError('Financial bridge ledger conservation failed')
    finance_complete=summary.get('independent_reconciliation')=='matched' and summary.get('breakdown_complete') is True and summary.get('final_marketplace_total') is not None
    if finance_complete and number(summary['final_marketplace_total'])!=ledger_total:raise ValueError('Financial bridge verified total mismatch')
    confirmed=known if finance_complete and not result['unclassified_deductions'] else None
    difference=confirmed-stats if confirmed is not None and stats is not None else None
    original=ledger_total if finance_complete else None
    result['status']='matched' if difference==0 else 'difference_present' if difference is not None else 'partial_sources'
    result['summary'].update(financial_advertising_rub=str(confirmed) if confirmed is not None else None,
        known_financial_advertising_rub=str(known),financial_minus_statistics_rub=str(difference) if difference is not None else None,
        unexplained_difference_rub=str(difference) if difference is not None else None,
        known_financial_gross_charges_rub=str(sum((number(r['expense_rub']) for r in result['financial_lines'] if number(r['expense_rub'])>0),ZERO)),
        known_financial_credits_or_corrections_rub=str(-sum((number(r['expense_rub']) for r in result['financial_lines'] if number(r['expense_rub'])<0),ZERO)),
        unclassified_deduction_net_rub=str(unknown),unclassified_deduction_absolute_rub=str(unknown_absolute),
        financial_lines_count=len(result['financial_lines']),unclassified_deduction_count=len(result['unclassified_deductions']),
        financial_source_reconciled=bool(finance_complete),financial_advertising_classification_complete=not result['unclassified_deductions'])
    result['comparison_only'].update(original_marketplace_net=str(original) if original is not None else None,
        remove_ledger_advertising_expense_rub=str(confirmed) if confirmed is not None else None,
        apply_statistics_expense_rub=str(-stats) if stats is not None else None,
        marketplace_net_on_statistics_basis=str(original+confirmed-stats) if original is not None and difference is not None else None,
        formula='original_marketplace_net + ledger_advertising_expense - statistics_expense',
        financial_total_changed=False,causal_matching_proven=False)
    stat_days,stat_daily_complete=source_days(advertising,raw_advertising)
    try:bill=billing_view(advertising,raw_advertising)
    except (ValueError,KeyError,TypeError):
        bill=billing_view({**advertising,'source':{}},None)
        bill['reason']='billing_identity_or_schema_failed'
    result['billing']=bill
    stat_total=sum(stat_days.values(),ZERO)
    result['statistics_daily']=dict(complete=stat_daily_complete,known_days_sum_rub=str(stat_total),
        account_minus_days_rub=str(stats-stat_total) if stats is not None and stat_daily_complete else None)
    start=date.fromisoformat(context['date_from']);end=date.fromisoformat(context['date_to'])
    for i in range((end-start).days+1):
        stamp=str(start+timedelta(days=i))
        result['daily'].append(dict(date=stamp,financial_known_expense_rub=str(days[stamp]),
            financial_expense_rub=str(days[stamp]) if confirmed is not None else None,
            statistics_expense_rub=str(stat_days[stamp]) if stat_daily_complete else None,
            billing_expense_rub=bill['days'].get(stamp,'0') if bill['status']=='available' else None))
    result['financial_expenses_by_type']={k:str(v) for k,v in types.items()}
    result['financial_categories_by_day']=[dict(date=stamp,category=category,signed_ledger_amount=str(value)) for (stamp,category),value in sorted(category_days.items())]
    result['financial_unallocated_by_category']=summary.get('unallocated',{}).get('by_category',{})
    result['source_dates']=dict(statistics_basis=context['date_basis'],financial_basis=fc['date_basis'],
        statistics_retrieved_at=advertising.get('retrieved_at'),financial_retrieved_at=financial.get('retrieved_at'),
        note='Одна календарная дата не доказывает связь статистического расхода с конкретным начислением.')
    return result


def _load_bridge(store,advertising,financial_snapshot_id=None):
    """Join saved immutable sources only. Never calls either marketplace or MPSTATS."""
    context=advertising['context'];market=context['market']
    fc={**{k:context[k] for k in FIELDS},'dataset':'financial_expenses_v1','date_basis':'rrDate' if market=='wb' else 'accrual_date'}
    finance=store.snapshot_by_id(financial_snapshot_id,fc) if financial_snapshot_id is not None else store.latest_snapshot(fc)
    if finance is None:return build_bridge(advertising,None,None)
    payload=finance['payload'];raw=store.snapshot_by_id(payload['raw_snapshot_id'],{**fc,'dataset':'financial_expenses_raw_v1'})
    adraw=store.snapshot_by_id(advertising['raw_snapshot_id'],{**context,'dataset':'advertising_raw_v1'}) if advertising.get('raw_snapshot_id') is not None else None
    bridge=build_bridge(advertising,payload,raw['payload'] if raw else None,adraw['payload'] if adraw else None)
    bridge['snapshot_ids']=dict(financial=finance['id'],financial_raw=raw['id'] if raw else None,
        advertising=advertising.get('snapshot_id'),advertising_raw=adraw['id'] if adraw else None)
    return bridge


def load_bridge(store,advertising,financial_snapshot_id=None):
    try:return _load_bridge(store,advertising,financial_snapshot_id)
    except (ValueError,KeyError,TypeError,AttributeError) as error:
        return dict(status='unavailable',reason='source_context_identity_or_schema_failed',
            error_type=type(error).__name__,context={k:advertising.get('context',{}).get(k) for k in FIELDS},
            message='Расшифровка не прошла проверку источников. Финансовый итог и реклама не изменены.')


def display_bridge(bridge,include_details):
    if include_details:return bridge
    result={k:v for k,v in bridge.items() if k not in ('financial_lines','unclassified_deductions')}
    if 'billing' in result:
        result['billing']={k:v for k,v in bridge['billing'].items() if k!='lines'}
        result['billing']['line_count']=len(bridge['billing'].get('lines',[]))
    return result
