from decimal import Decimal as D
from readonly_mcp.profit_unit_allocation import allocate_by_units,allocate_forecast


def test_largest_remainder_is_exact_signed_and_stable():
    assert allocate_by_units('0.01',{'2':1,'1':1,'3':1})=={'1':'0.01','2':'0.00','3':'0.00'}
    amounts=allocate_by_units('-1.005',{'1':2,'2':1})
    assert sum(map(D,amounts.values()))==D('-1.005')
    assert amounts['1']=='-0.670' and amounts['2']=='-0.335'


def fixture():
    report=dict(by_sku={'1':dict(revenue='100',marketplace_net='80',sold_cogs='20',sold_units=1,returned_units=0),'2':dict(revenue='200',marketplace_net='160',sold_cogs='40',sold_units=3,returned_units=1)},shared={'marketplace_net':'-12'})
    forecast=dict(status='forecast',profit='144',tax='24',return_applications=[],missing_inputs=[])
    return report,forecast


def test_common_load_follows_gross_sold_units_and_keeps_direct_expenses():
    report,f=fixture()
    inputs={'expenses':[dict(id='shared',amount='8',sku=None),dict(id='direct',amount='12',sku='1')]}
    # 60 + 120 - 12 shared financial - 8 shared external - 12 direct - 24 tax = 124.
    f['profit']='124'
    result=allocate_forecast(report,f,inputs,[])
    assert result['allocation']['basis_units']==4
    assert result['by_sku']['1']['shared_load']=='11.00'
    assert result['by_sku']['2']['shared_load']=='33.00'
    assert result['by_sku']['1']['profit']=='37.00'
    assert result['by_sku']['2']['profit']=='87.00'
    assert sum(D(r['profit']) for r in result['by_sku'].values())==D(f['profit'])
    assert result['allocation']['reconciled'] is True


def test_no_units_never_hides_unallocated_cost():
    report,f=fixture()
    for row in report['by_sku'].values():row['sold_units']=0
    result=allocate_forecast(report,f,{},[])
    assert result['allocation']['status']=='needs_units'
    assert all(p['profit'] is None for p in result['by_sku'].values())


def test_actual_sku_tax_and_return_recovery_remain_direct():
    report,f=fixture();f.update(profit='149',return_applications=[dict(line_id='r',amount='5')])
    result=allocate_forecast(report,f,{'taxes_complete':True,'taxes':[dict(sku='1',amount='4')]},[dict(line_id='r',kind='return',sku='2')])
    assert result['by_sku']['1']['direct_taxes']=='4'
    assert result['by_sku']['2']['recovered_return_cogs']=='5'
    assert result['by_sku']['1']['shared_load']=='8.00'
    assert result['by_sku']['2']['shared_load']=='24.00'


def test_shared_credit_reduces_load_and_return_only_gets_no_weight():
    report,f=fixture();report['shared']['marketplace_net']='12';f.update(profit='168')
    result=allocate_forecast(report,f,{},[])
    assert result['by_sku']['1']['shared_financial_load']=='-3.00'
    assert result['by_sku']['2']['shared_financial_load']=='-9.00'
    report['by_sku']['2']['sold_units']=0
    result=allocate_forecast(report,f,{},[])
    assert result['by_sku']['2']['shared_load']=='0.00'
