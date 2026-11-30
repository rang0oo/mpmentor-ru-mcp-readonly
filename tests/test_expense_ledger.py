from decimal import Decimal
import pytest
from readonly_mcp.expense_ledger import normalize_ozon, normalize_wb, summarize_ledger


def money(value): return {'amount':str(value),'currency':'RUB'}

def accrual(identifier=1, total='60', **parts):
    return {**dict(accrual_id=identifier,date='2026-11-22',total_amount=money(total)),**parts}

def test_ozon_decomposes_total_without_counting_aliases_bonus_or_delivery_twice():
    raw=accrual(posting={'products':[{'sku':10,'quantity':1,'commission':{
        'sale_amount':money(100),'sale_price':money(60),'bonus':money(40),
        'sale_commission':money(-20),'commission':money(-20)},
        'delivery':{'total_accrued':money(-20),'services':[{'type_id':32,'accrued':money(-20)}]}}]})
    op=normalize_ozon([raw],{32:'Logistic'})[0]
    assert sum(Decimal(e['signed_amount']) for e in op['entries'])==Decimal(60)
    assert len(op['entries'])==3
    assert op['breakdown_complete']
    result=summarize_ledger([op])
    assert result['by_category']=={'sales':'100','commission':'-20','logistics':'-20'}
    assert result['signed_operations_total']=='60'


def test_ozon_unknown_fees_and_residual_preserved_not_silently_classified():
    raw=accrual(total='-11',item_fees={'fees':[{'sku':10,'fees':[{'type_id':999,'accrued':money(-10)}]}]})
    op=normalize_ozon([raw],{})[0]
    assert not op['breakdown_complete']
    assert sum(Decimal(e['signed_amount']) for e in op['entries'])==-11
    assert op['entries'][-1]['sku'] is None
    assert op['entries'][-1]['category']=='unexplained'
    assert 'unknown_type:999' in op['issues']


def test_ozon_multisku_and_shared_credits_stay_on_their_original_scope():
    ops=normalize_ozon([accrual(total='-12',item_fees={'fees':[
        {'sku':10,'fees':[{'type_id':1,'accrued':money(-5)}]},
        {'sku':20,'fees':[{'type_id':1,'accrued':money(-7)}]}]}),
        accrual(2,total='3',non_item_fee={'type_id':1,'accrued':money(3)})],{1:'Acquiring'})
    report=summarize_ledger(ops)
    assert report['by_sku']['10']['signed_amount']=='-5'
    assert report['by_sku']['20']['signed_amount']=='-7'
    assert report['unallocated']['signed_amount']=='3'
    assert report['signed_operations_total']=='-9'


def test_duplicate_identity_is_rejected_even_if_values_equal():
    with pytest.raises(ValueError,match='uplicate'):normalize_ozon([accrual(),accrual()],{})


def test_unknown_schema_branch_and_delivery_gap_block_full_breakdown():
    raw=accrual(total='-20',posting={'products':[{'sku':10,'delivery':{
        'total_accrued':money(-20),'services':[{'type_id':32,'accrued':money(-19)}]}}]},future_branch={})
    op=normalize_ozon([raw],{32:'Logistic'})[0]
    assert not op['breakdown_complete']
    assert any(e['category']=='unexplained' for e in op['entries'])


def wb(identifier=1,**fields):
    base=dict(rrdId=identifier,reportId=100,reportType=1,rrDate='2026-11-22',currency='RUB',nmId=10,
      vendorCode='a',docTypeName='Продажа',sellerOperName='Продажа',retailAmount='100',forPay='80',
      deliveryService='0',paidStorage='0',paidAcceptance='0',penalty='0',deduction='0',
      additionalPayment='0',rebillLogisticCost='0',installmentCofinancingAmount='0',
      cashbackAmount='0',cashbackDiscount='0',cashbackCommissionChange='0',paymentSchedule='0',
      acquiringFee='5',ppvzSalesCommission='15')
    return {**base,**fields}


def test_wb_embedded_commission_and_acquiring_are_diagnostics_not_extra_charges():
    op=normalize_wb([wb(deliveryService='12',paidStorage='2')])[0]
    assert op['diagnostics']['acquiringFee']=='5'
    assert sum(Decimal(e['signed_amount']) for e in op['entries'])==66
    assert op['entries'][0]['category']=='sales'
    assert op['entries'][1]['signed_amount']=='-15'
    assert op['entries'][2]['signed_amount']=='-5'
    assert op['breakdown_complete']  # effective bridge; final total still requires report control


def test_wb_returns_and_signed_reversals_and_zero_sku_are_preserved():
    ops=normalize_wb([wb(docTypeName='Возврат',sellerOperName='Возврат'),
        wb(2,nmId=0,docTypeName='',forPay='0',paidStorage='-2',retailAmount='0')])
    report=summarize_ledger(ops)
    assert report['signed_operations_total']=='-78'
    assert report['unallocated']['signed_amount']=='2'
    assert ops[0]['entries'][0]['signed_amount']=='-100'
    assert ops[0]['entries'][1]['signed_amount']=='15'


def test_wb_unverified_adjustments_are_visible_and_block_complete_total():
    op=normalize_wb([wb(cashbackDiscount='10')])[0]
    assert op['embedded_disclosures']['cashbackDiscount']=='10'
    assert op['provisional']
    assert summarize_ledger([op])['final_marketplace_total'] is None


def test_currency_and_missing_required_money_are_not_zero():
    with pytest.raises(ValueError):normalize_ozon([accrual(total_amount={'amount':'1','currency':'CNY'})],{})
    row=wb();del row['paidStorage']
    with pytest.raises(ValueError):normalize_wb([row])


def test_report_identity_does_not_merge_different_reports():
    ops=normalize_wb([wb(),wb(reportId=101)])
    assert len(ops)==2
    with pytest.raises(ValueError):normalize_wb([wb(),wb()])


@pytest.mark.parametrize('identifier',[None,True,''])
def test_invalid_ozon_identity_is_rejected(identifier):
    with pytest.raises(ValueError): normalize_ozon([accrual(identifier)],{})


def test_zero_net_residual_does_not_hide_delivery_gap_from_unknown_product_branch():
    raw=accrual(total='0',posting={'products':[{'sku':10,'mystery':{'amount':'3'}}]})
    assert not normalize_ozon([raw],{})[0]['breakdown_complete']


def test_summary_exposes_embedded_disclosures_and_distinguishes_internal_conservation():
    result=summarize_ledger(normalize_wb([wb(cashbackDiscount='10')]))
    assert result['embedded_disclosures_raw_sum']=={'cashbackDiscount':'10'}
    assert result['source_conservation_verified'] is None
    assert result['provisional']
    assert result['independent_reconciliation']=='not_performed'
    assert result['source_fields_raw_sum']['acquiringFee']=='5'
