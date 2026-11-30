from datetime import date
from copy import deepcopy
from decimal import Decimal
from readonly_mcp.advertising_analysis import parse_wb_stats,reconcile_advertising

START=date(2026,11,9);END=date(2026,11,15)

def native():
 def day(stamp,total,platform):
  return dict(date=stamp,sum=total,apps=[dict(appType=32,sum=platform,nms=[dict(nmId=10,sum=platform,views=100,clicks=10,atbs=2,orders=1,shks=1,sum_price=100)])])
 return [dict(advertId=1,currency='RUB',sum='30.02',days=[day('2026-11-09','10.01','10.02'),day('2026-11-10','20.01','20.02')])]


def test_native_difference_is_localized_and_not_called_confirmed_rounding():
 f=parse_wb_stats(native(),START,END)[0]
 assert f['expense_rub']=='30.02';assert f['products'][0]['expense_rub']=='30.04'
 assert f['component_difference_rub']=='-0.02'
 source=f['source_reconciliation'];assert source['difference_count']==2
 mismatches=[n for n in source['nodes'] if n['difference_rub'] not in (None,'0','0.00')]
 assert {n['parent_level'] for n in mismatches}=={'day'}
 assert all(n['difference_rub']=='-0.01' for n in mismatches)
 assert all(n['status']=='rounding_compatible_unconfirmed' for n in mismatches)
 assert all(n['cause_confirmed'] is False for n in mismatches)


def test_known_account_total_remains_usable_while_sku_residual_is_explicit():
 f=parse_wb_stats(native(),START,END)
 r=reconcile_advertising({'1':'30.02'},f,{'10':{'ordered_rub':'100','sales_rub':'90','realized_rub':'80'}},True,bases_complete=True)
 assert r['summary']['control_reconciliation_complete'] is True
 assert r['summary']['allocation_complete'] is False
 assert r['summary']['expense_rub']=='30.02';assert r['summary']['drr_in_orders']==30.02
 assert r['summary']['reported_component_difference_rub']=='-0.02'
 assert r['summary']['confirmed_shared_expense_rub']=='0'
 assert r['products'][0]['direct_expense_rub']=='30.04'
 assert r['products'][0]['expense_rub'] is None
 assert r['campaigns'][0]['source_reconciliation']['difference_count']==2


def test_large_source_difference_is_visible_and_requires_review():
 raw=native();raw[0]['sum']='300.02';raw[0]['days'][0]['sum']='280.01'
 f=parse_wb_stats(raw,START,END)[0];r=reconcile_advertising({'1':'300.02'},[f],{},True)
 assert f['component_difference_rub']=='269.98'
 assert any(n['status']=='difference_requires_review' for n in f['source_reconciliation']['nodes'])
 assert r['summary']['reported_component_difference_absolute_rub']=='269.98'
 assert r['summary']['allocation_complete'] is False


def test_opposite_differences_do_not_disappear_in_net_zero():
 a=parse_wb_stats(native(),START,END)[0];b=deepcopy(a);b['campaign_id']='2';b['expense_rub']='30.06';b['component_difference_rub']='0.02'
 r=reconcile_advertising({'1':'30.02','2':'30.06'},[a,b],{},True)
 assert r['summary']['reported_component_difference_rub']=='0.00'
 assert r['summary']['reported_component_difference_absolute_rub']=='0.04'
 assert r['summary']['campaigns_with_component_differences']==2
 assert not r['summary']['allocation_complete']


def test_missing_intermediate_totals_are_unknown_and_duplicates_rejected():
 import pytest
 raw=native();del raw[0]['days'][0]['sum']
 f=parse_wb_stats(raw,START,END)[0]
 assert not f['source_reconciliation']['hierarchy_complete']
 assert any(n['status']=='unavailable' for n in f['source_reconciliation']['nodes'])
 raw=native();raw[0]['days'][0]['apps'].append({'appType':32,'sum':'0','nms':[]})
 with pytest.raises(ValueError):parse_wb_stats(raw,START,END)


def test_opposite_hierarchy_differences_inside_one_campaign_are_not_hidden():
 raw=native();raw[0]['days'][1]['apps'][0]['sum']='20.00';raw[0]['days'][1]['apps'][0]['nms'][0]['sum']='20.00'
 f=parse_wb_stats(raw,START,END)[0];assert Decimal(f['component_difference_rub'])==0
 r=reconcile_advertising({'1':'30.02'},[f],{},True)
 assert r['summary']['source_hierarchy_difference_count']==2
 assert not r['summary']['sku_detail_reconciliation_complete']
 assert not r['summary']['allocation_complete']


def test_public_report_is_saved_with_warning_and_export_keeps_originals(monkeypatch,tmp_path):
 import asyncio,json
 from pathlib import Path
 from readonly_mcp import advertising_report as report
 monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path));monkeypatch.setattr(report,'active_cabinet',lambda market:'shop')
 async def collect(*args):return dict(controls={'1':'30.02'},fragments=parse_wb_stats(native(),START,END),control_complete=True,source={'kind':'WB fullstats'},raw={'stats':native()},clusters={'status':'ok'})
 async def bases(*args):return {'10':{'ordered_rub':'100','sales_rub':'90','realized_rub':'80'}},True,'shop'
 monkeypatch.setattr(report,'collect_wb',collect);monkeypatch.setattr(report,'seller_bases',bases)
 def call(action):return asyncio.run(report.business_advertising(action,'wb',START,END,include_details=True))
 result=call('refresh');assert result['status']=='saved_with_component_differences'
 assert result['summary']['drr_in_orders']==30.02
 assert call('saved')['summary']==result['summary']
 raw=json.loads(Path(call('export')['path']).read_text())
 assert raw['fragments'][0]['expense_rub']=='30.02'
 assert raw['fragments'][0]['products'][0]['expense_rub']=='30.04'
 assert raw['fragments'][0]['source_reconciliation']['difference_count']==2
