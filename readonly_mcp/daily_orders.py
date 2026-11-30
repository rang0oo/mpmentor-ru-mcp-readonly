"""Checked order-date days from native funnel; never proportional allocation."""
from datetime import date,datetime,timezone
from decimal import Decimal


async def attach_wb_daily(request,period):
    from readonly_mcp.pulse_sources import fetch_wb_periods
    start=date.fromisoformat(period['date_from']);end=date.fromisoformat(period['date_to'])
    days=await fetch_wb_periods(request,end,end,history_periods=(end-start).days)
    period['daily']=[dict(sku=sku,date=p['date_from'],ordered_units=r['ordered_units'],revenue=r['ordered_rub'],
        cohort_buyouts=r['cohort_buyouts'],cohort_cancellations=r['cohort_cancellations']) for p in days for sku,r in p['rows'].items()]
    period['daily_dates_complete']=[p['date_from'] for p in days]
    period['daily_control']=checked_daily(period)
    period['daily_retrieved_at']=datetime.now(timezone.utc).isoformat()


def checked_daily(period):
    if not period.get('complete') or 'daily' not in period:return {'status':'unavailable','rows':[]}
    try:
        seen=set();totals={};rows=[]
        for r in period['daily']:
            sku=str(r['sku']);day=r['date'];date.fromisoformat(day)
            if not period['date_from']<=day<=period['date_to'] or (sku,day) in seen:raise ValueError('Duplicate or invalid day')
            seen.add((sku,day));units=Decimal(str(r['ordered_units']));value=Decimal(str(r['revenue']))
            if not units.is_finite() or not value.is_finite() or units<0 or value<0 or units!=units.to_integral_value():raise ValueError('Invalid daily money or units')
            target=totals.setdefault(sku,[Decimal(0),Decimal(0)]);target[0]+=units;target[1]+=value
            rows.append(dict(sku=sku,date=day,ordered_units=str(units),ordered_amount=str(value)))
        expected=period['rows'];differences=[];unit_mismatch=False;net=Decimal(0);absolute=Decimal(0)
        for sku in set(totals)|set(expected):
            actual=totals.get(sku,[Decimal(0),Decimal(0)]);row=expected.get(sku,{'ordered_units':'0','ordered_rub':'0'})
            units_delta=actual[0]-Decimal(row['ordered_units']);money_delta=actual[1]-Decimal(row['ordered_rub'])
            unit_mismatch|=units_delta!=0;net+=money_delta;absolute+=abs(money_delta)
            if units_delta or money_delta:differences.append(dict(sku=sku,units_delta=str(units_delta),amount_delta=str(money_delta)))
        return dict(status='mismatch' if unit_mismatch else 'money_difference' if differences else 'matched',rows=rows,
            differing_skus=sorted(r['sku'] for r in differences),differences=differences,amount_delta=str(net),amount_absolute_delta=str(absolute),date_basis='order_date')
    except (ValueError,KeyError,TypeError,ArithmeticError):return dict(status='invalid',rows=[])
