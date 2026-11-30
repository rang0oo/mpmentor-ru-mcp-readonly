"""Independent native financial controls. Never reconcile different periods or scopes."""
from datetime import date, timedelta
from readonly_mcp.expense_ledger import number, ZERO, WB_SEPARATE


def check(name, actual, expected):
    delta=actual-expected
    return dict(metric=name,actual=str(actual),expected=str(expected),difference=str(delta),matched=delta==0)


def reconcile_wb(rows, operations, controls, start, end):
    groups={}; anchors={}; checks=[]
    for row in rows: groups.setdefault((row['reportId'],row['reportType']),[]).append(row)
    for row in controls:
        key=(row['reportId'],row['reportType'])
        if key in anchors: raise ValueError('Duplicate WB control report')
        if row['currency']!='RUB' or not start<=row['dateFrom']<=row['dateTo']<=end:
            raise ValueError('WB control currency/period mismatch')
        anchors[key]=row
    if set(groups)!=set(anchors):
        return dict(status='mismatch',reason='report_identity_coverage',control_total=None,checks=[])
    total=ZERO
    by_id={op['operation_id']:op for op in operations}
    for key,group in groups.items():
        anchor=anchors[key];prefix=f'{key[0]}:{key[1]}:'
        for field in ('retailAmount','forPay',*WB_SEPARATE):
            actual=sum((number(r[field])*(-1 if r['docTypeName']=='Возврат' and field in ('retailAmount','forPay') else 1) for r in group),ZERO)
            checks.append(check(prefix+field,actual,number(anchor[field+'Sum'])))
        actual=sum((number(e['signed_amount']) for r in group
            for e in by_id[f"{r['reportId']}:{r['reportType']}:{r['rrdId']}"]['entries']),ZERO)
        expected=number(anchor['bankPaymentSum']);total+=expected
        checks.append(check(prefix+'bankPaymentSum',actual,expected))
    return dict(status='matched' if all(c['matched'] for c in checks) else 'mismatch',
        source='wb_post_api_finance_sales_reports_list',control_total=str(total),checks=checks,
        meaning='Report amount due; not a confirmed bank transfer or profit')


def reconcile_ozon(ledger_total, details, start, end):
    ordered=sorted(details,key=lambda r:r['period']['begin']);following=date.fromisoformat(start)
    total=ZERO;checks=[];previous_balance=None
    for row in ordered:
        begin=date.fromisoformat(row['period']['begin'][:10]);last=date.fromisoformat(row['period']['end'][:10])
        if begin!=following or last<begin or str(last)>end:
            return dict(status='period_mismatch',control_total=None,checks=[])
        following=last+timedelta(days=1)
        # Loan/invoice movements need a separate contract before accounting as trade income.
        if number(row['loan']) or number(row['invoice_transfer']):
            return dict(status='unsupported_cash_movement',control_total=None,checks=[])
        payments=ZERO
        for payment in row['payments']:
            if payment['currency_code']!='RUB':raise ValueError('Ozon cash control currency mismatch')
            payments+=number(payment['payment'])
        opening=number(row['begin_balance_amount']);closing=number(row['end_balance_amount'])
        if previous_balance is not None:checks.append(check('balance_continuity:'+str(begin),opening,previous_balance))
        previous_balance=closing
        total+=closing-opening-payments
    if following!=date.fromisoformat(end)+timedelta(days=1):
        return dict(status='period_mismatch',control_total=None,checks=[])
    checks.append(check('accruals_vs_balance_change_excluding_bank_payments',number(ledger_total),total))
    return dict(status='matched' if all(c['matched'] for c in checks) else 'mismatch',
        source='ozon_get_financial',control_total=str(total),checks=checks,
        formula='sum(end_balance_amount - begin_balance_amount - sum(payments.payment))',
        meaning='Net marketplace accruals excluding transfers; not profit')
