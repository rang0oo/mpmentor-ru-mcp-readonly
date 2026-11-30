from decimal import Decimal
import pytest
from readonly_mcp.advertising_analysis import reconcile_advertising,parse_ozon_expenses,parse_wb_stats
from datetime import date
D=date(2026,11,22)


def piece(campaign,expense,sku='10'):
 return dict(campaign_id=campaign,scope='cpc',expense_rub=expense,products=[dict(sku=sku,expense_rub=expense)])


def test_campaign_controls_prevent_double_counting_and_keep_unmapped_costs_shared():
 r=reconcile_advertising({'1':'20','2':'5'},[piece('1','20')],{'10':{'ordered_rub':'100','sales_rub':'90','realized_rub':'80'}},True)
 assert r['summary']['expense_rub']=='25'
 assert r['summary']['unallocated_expense_rub']=='5'
 assert r['products'][0]['direct_expense_rub']=='20'
 assert r['products'][0]['expense_rub'] is None
 assert r['products'][0]['drr_direct_in_orders']==20
 assert r['summary']['drr_in_orders'] is None  # denominator does not cover all seller SKU
 with pytest.raises(ValueError):reconcile_advertising({'1':'20'},[piece('1','20'),piece('1','20')],{},True)


def test_drr_uses_explicit_complete_seller_base_and_ratio_of_sums():
 bases={'10':{'ordered_rub':'100','sales_rub':'90','realized_rub':'80'},'20':{'ordered_rub':'900','sales_rub':'810','realized_rub':'720'}}
 r=reconcile_advertising({'1':'20','2':'30'},[piece('1','20'),piece('2','30','20')],bases,True,bases_complete=True)
 assert r['summary']['drr_in_orders']==5
 assert r['summary']['drr_in_net_sales']==6.25
 assert r['products'][0]['drr_in_orders']==20
 assert r['products'][0]['drr_in_net_sales']==25
 assert r['summary']['allocation_complete']


def test_mismatch_and_negative_corrections_visible_not_renormalized():
 r=reconcile_advertising({'1':'-3'},[piece('1','-2')],{},True)
 assert r['summary']['unallocated_expense_rub']=='-1'
 assert not r['summary']['allocation_complete']
 assert r['campaigns'][0]['difference_rub']=='-1'
 assert not r['campaigns'][0]['reconciled']


def test_unknown_cabinet_campaign_fragment_cannot_enter_report():
 with pytest.raises(ValueError):reconcile_advertising({'1':'20'},[piece('2','20')],{},True)


def test_ozon_control_csv_keeps_bonus_as_diagnostic_not_extra_cost():
 text='ID;Дата;Название;Расход;Расход бонусов;Расход с абонентского счета\n1;2026-11-22;a;10,00;3,00;2,00\n'
 result=parse_ozon_expenses(text,D,D)
 assert result['campaigns']=={'1':'10.00'}
 assert result['days'][0]['bonus_expense_rub']=='3.00'
 with pytest.raises(ValueError):parse_ozon_expenses(text+text.splitlines()[1]+'\n',D,D)


def test_wb_campaign_day_platform_sku_and_metrics_are_not_added_twice():
 item=dict(nmId=10,sum=20,views=100,clicks=10,atbs=2,orders=1,shks=1,sum_price=100)
 raw=[dict(advertId=1,currency='RUB',sum=20,days=[dict(date=str(D),apps=[dict(appType=32,nms=[item])])])]
 result=parse_wb_stats(raw,D,D)
 assert result[0]['expense_rub']=='20'
 assert result[0]['products'][0]['views']=='100'
 assert result[0]['products'][0]['ctr_percent']==10
 raw[0]['days'][0]['apps'][0]['nms'].append(item)
 with pytest.raises(ValueError):parse_wb_stats(raw,D,D)


def test_missing_control_scope_withholds_account_total_and_drr():
 r=reconcile_advertising({'1':'20'},[piece('1','20')],{},False)
 assert r['summary']['expense_rub'] is None
 assert r['summary']['known_expense_rub']=='20'
 assert not r['summary']['allocation_complete']


def test_statistics_are_grouped_by_scope_and_rates_use_matching_expense():
 a=piece('1','20');a['products'][0].update(views='100',clicks='10')
 b=piece('2','30');b['scope']='cpo_all_orders';b['products'][0].update(attributed_units='3')
 r=reconcile_advertising({'1':'20','2':'30'},[a,b],{},True)
 metrics=r['products'][0]['metrics_by_scope']
 assert metrics['cpc']['ctr_percent']==10
 assert Decimal(metrics['cpc']['cpc_rub'])==2
 assert metrics['cpo_all_orders']['views'] is None
 assert Decimal(metrics['cpo_all_orders']['cpo_rub'])==10


def test_missing_counters_in_one_campaign_withhold_combined_rate():
 a=piece('1','20');a['products'][0].update(clicks='10',views='100')
 b=piece('2','30')
 r=reconcile_advertising({'1':'20','2':'30'},[a,b],{},True)
 assert r['products'][0]['metrics_by_scope']['cpc']['cpc_rub'] is None


def test_confirmed_shared_campaign_is_reconciled_without_fabricated_sku_allocation():
 fragment=dict(campaign_id='media:1',scope='wb_media',expense_rub='100',products=[],shared_scope=True,
               metrics={'views':'1000','clicks':'10'})
 r=reconcile_advertising({'media:1':'100'},[fragment],{},True)
 assert r['summary']['control_reconciliation_complete']
 assert not r['summary']['allocation_complete']
 assert r['summary']['confirmed_shared_expense_rub']=='100'
 assert r['summary']['unmatched_expense_rub']=='0'
 assert r['campaigns'][0]['reconciled']
 assert r['campaigns'][0]['statistics']['views']=='1000'
 assert r['products']==[]


def test_reported_total_matches_control_while_component_difference_remains_unallocated():
 fragment=piece('1','20.02');fragment.update(expense_rub='20.01',component_difference_rub='-0.01')
 r=reconcile_advertising({'1':'20.01'},[fragment],{},True)
 assert r['summary']['control_reconciliation_complete']
 assert not r['summary']['allocation_complete']
 assert r['summary']['unallocated_expense_rub']=='-0.01'
 assert r['summary']['reported_component_difference_rub']=='-0.01'
 assert r['summary']['confirmed_shared_expense_rub']=='0'
 assert r['products'][0]['expense_rub'] is None
 fragment['component_difference_rub']='-0.02'
 with pytest.raises(ValueError):reconcile_advertising({'1':'20.01'},[fragment],{},True)


def test_cpc_weekly_basis_can_use_exact_independent_daily_matches_without_rounding_tolerance():
 from readonly_mcp.advertising_analysis import align_daily_controls
 f=piece('1','20.02');f.update(expense_rub='20.01',component_difference_rub='-0.01',days=[
  dict(date='2026-11-16',expense_rub='10.01'),dict(date='2026-11-17',expense_rub='10.01')])
 days=[dict(campaign_id='1',date='2026-11-16',expense_rub='10.01'),dict(campaign_id='1',date='2026-11-17',expense_rub='10.01')]
 aligned=align_daily_controls([f],days)
 r=reconcile_advertising({'1':'20.02'},aligned,{},True)
 assert r['summary']['allocation_complete']
 assert r['campaigns'][0]['reported_aggregate_difference_rub']=='-0.01'
 assert r['summary']['expense_rub']=='20.02'
 assert r['summary']['unallocated_expense_rub']=='0.00'
 days[0]['expense_rub']='10.00'
 assert align_daily_controls([f],days)[0]['expense_rub']=='20.01'
