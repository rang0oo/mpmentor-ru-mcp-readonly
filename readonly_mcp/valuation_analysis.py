"""Transparent balance and sensitivity arithmetic; no market price claims."""
from datetime import date,timedelta
from decimal import Decimal
from readonly_mcp.valuation_inputs import CATEGORIES


def analyze_book(book,as_of):
    if any(e.date!=as_of for e in book.entries):raise ValueError('All balances must refer to the exact valuation date')
    categories={}
    for category in CATEGORIES:
        subtotal=sum((Decimal(e.amount) for e in book.entries if e.category==category),Decimal(0))
        complete=category in book.complete_categories and book.no_overlap_confirmed
        categories[category]=dict(known_subtotal=str(subtotal),complete=complete,amount=str(subtotal) if complete else None)
    assets=sum((Decimal(e.amount) for e in book.entries if e.category!='liabilities'),Decimal(0))
    debts=sum((Decimal(e.amount) for e in book.entries if e.category=='liabilities'),Decimal(0))
    complete=all(v['complete'] for v in categories.values())
    return dict(as_of=str(as_of),categories=categories,known_assets_rub=str(assets),known_liabilities_rub=str(debts),
        net_assets_rub=str(assets-debts) if complete else None,status='confirmed_inputs' if complete else 'needs_inputs',
        entries=[e.model_dump(mode='json',exclude_none=True) for e in book.entries],
        missing_categories=[k for k,v in categories.items() if not v['complete']],
        no_overlap_confirmed=book.no_overlap_confirmed,
        formula='cash + receivables + owned inventory + other assets − liabilities',
        note='Балансовая оценка по подтверждённым пользовательским вводам. Не рыночная стоимость; разные методы не складываются.')


def profit_scenarios(scenarios,history,as_of):
    indexed={r['snapshot_id']:r for r in history};results=[]
    for scenario in scenarios:
        result=dict(id=scenario.id,values=None,reason=None,justification=scenario.justification,
            multiples=dict(low=scenario.multiple_low,base=scenario.multiple_base,high=scenario.multiple_high),
            source_snapshot_ids=scenario.profit_snapshot_ids,method='annualized_confirmed_net_profit_equity_sensitivity',
            formula='sum(confirmed net profit) / covered days × 365 × explicit multiple',
            limitations='Сценарий чувствительности, не рыночная цена. Не учитывает будущую сезонность, акции и переносимость бизнеса. Запасы, деньги и долги повторно не добавляются.')
        rows=[indexed.get(i) for i in scenario.profit_snapshot_ids]
        if any(not r or not r.get('verified') for r in rows):result['reason']='Нужны точные подтверждённые отчёты прибыли этого кабинета'
        else:
            rows.sort(key=lambda r:r['date_from']);expected=None;days=0;total=Decimal(0)
            for row in rows:
                start=date.fromisoformat(row['date_from']);end=date.fromisoformat(row['date_to'])
                if start>end or end>as_of or (expected is not None and start!=expected):
                    result['reason']='История должна быть непрерывной, без перекрытий и будущих дат';break
                expected=end+timedelta(days=1);days+=(end-start).days+1;total+=Decimal(row['profit'])
            if result['reason'] is None:
                if days<90:result['reason']='Нужно минимум 90 непрерывных дней подтверждённой прибыли; короткий период не экстраполируется'
                elif total<=0:result['reason']='Неположительная прибыль: модель положительного мультипликатора неприменима'
                else:
                    annual=total/Decimal(days)*365
                    result.update(values={k:str(annual*Decimal(v)) for k,v in result['multiples'].items()},
                        normalized_annual_profit=str(annual),covered_days=days,date_from=rows[0]['date_from'],date_to=rows[-1]['date_to'],
                        reliability='limited_history' if days<365 else 'historical_scenario_not_market_price')
        results.append(result)
    return results
