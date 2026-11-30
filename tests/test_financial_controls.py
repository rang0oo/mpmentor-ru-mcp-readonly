from decimal import Decimal
from readonly_mcp.expense_ledger import normalize_wb, summarize_ledger
from readonly_mcp.financial_controls import reconcile_wb, reconcile_ozon
from test_expense_ledger import wb


def test_wb_decomposition_conserves_pay_and_reconciles_independent_report():
    rows=[wb(retailAmount='100',forPay='80',acquiringFee='5',deliveryService='12',rebillLogisticCost='3',cashbackDiscount='4')]
    ops=normalize_wb(rows)
    summary=summarize_ledger(ops)
    assert summary['by_category']=={'sales':'100','commission':'-15','acquiring':'-5','logistics':'-12'}
    controls=[dict(reportId=100,reportType=1,currency='RUB',dateFrom='2026-11-22',dateTo='2026-11-22',
        forPaySum='80',retailAmountSum='100',deliveryServiceSum='12',paidStorageSum='0',paidAcceptanceSum='0',
        penaltySum='0',deductionSum='0',additionalPaymentSum='0',bankPaymentSum='68',
        cashbackAmountSum='0',cashbackDiscountSum='4',cashbackCommissionChangeSum='0',paymentSchedule='0')]
    result=reconcile_wb(rows,ops,controls,'2026-11-22','2026-11-22')
    assert result['status']=='matched'
    assert result['control_total']=='68'
    controls[0]['bankPaymentSum']='67'
    assert reconcile_wb(rows,ops,controls,'2026-11-22','2026-11-22')['status']=='mismatch'
    assert reconcile_wb(rows,ops,[],'2026-11-22','2026-11-22')['status']=='mismatch'


def test_ozon_control_must_cover_exact_period_not_expanded_week():
    cash=[dict(period=dict(begin='2026-11-16T00:00:00Z',end='2026-11-22T00:00:00Z'),
        begin_balance_amount=10,end_balance_amount=40,payments=[dict(payment=-20,currency_code='RUB')],loan=0,invoice_transfer=0)]
    assert reconcile_ozon('50',cash,'2026-11-16','2026-11-22')['status']=='matched'
    assert reconcile_ozon('51',cash,'2026-11-16','2026-11-22')['status']=='mismatch'
    assert reconcile_ozon('50',cash,'2026-11-22','2026-11-22')['status']=='period_mismatch'


def test_ozon_effective_commission_differs_from_nominal_without_creating_residual():
    from readonly_mcp.expense_ledger import normalize_ozon
    from test_expense_ledger import accrual,money
    raw=accrual(total='82.17',posting={'products':[dict(sku=10,commission=dict(
        sale_amount=money('161.6'),sale_commission=money('-16.83'),commission=money('-79.43')))]})
    op=normalize_ozon([raw],{})[0]
    assert op['breakdown_complete']
    assert op['entries'][1]['signed_amount']=='-79.43'


def test_ozon_bank_transfers_are_excluded_and_loan_cannot_be_silently_counted_as_sales():
    row=dict(period=dict(begin='2026-11-16',end='2026-11-22'),begin_balance_amount=100,
        end_balance_amount=90,payments=[dict(payment=-60,currency_code='RUB')],loan=0,invoice_transfer=0)
    assert reconcile_ozon('50',[row],'2026-11-16','2026-11-22')['status']=='matched'
    row['loan']=5
    assert reconcile_ozon('50',[row],'2026-11-16','2026-11-22')['status']=='unsupported_cash_movement'


def test_unknown_wb_payment_preserves_money_but_blocks_complete_classification():
    op=normalize_wb([wb(sellerOperName='Future payment operation')])[0]
    assert not op['breakdown_complete']
    assert op['entries'][0]['signed_amount']=='80'
    assert op['issues']==['unknown_WB_payment_operation:Future payment operation']
