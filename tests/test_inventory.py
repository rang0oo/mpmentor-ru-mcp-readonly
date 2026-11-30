from datetime import date
from decimal import Decimal
import pytest


def test_stock_normalization_keeps_schemes_reserves_and_transit_separate():
 from readonly_mcp.inventory_analysis import normalize_ozon,normalize_wb
 rows=normalize_ozon([{'offer_id':'a','product_id':1,'stocks':[
  {'sku':10,'type':'fbo','present':12,'reserved':2},
  {'sku':10,'type':'fbs','present':7,'reserved':3}]}])
 assert [(r['scheme'],r['available']) for r in rows]==[('fbo',10),('fbs',4)]
 wb=normalize_wb([{'nmId':10,'chrtId':20,'warehouseId':-999999,'quantity':12,'inWayToClient':5,'inWayFromClient':3}])
 assert wb[0]['available']==12;assert wb[0]['reserved'] is None
 assert wb[0]['to_customer']==5;assert wb[0]['from_customer']==3
 assert wb[0]['incoming_supply'] is None


def test_negative_inconsistent_or_duplicate_stock_is_rejected():
 from readonly_mcp.inventory_analysis import normalize_ozon,normalize_wb
 with pytest.raises(ValueError):normalize_ozon([{'offer_id':'a','product_id':1,'stocks':[{'sku':10,'type':'fbo','present':1,'reserved':2}]}])
 row={'nmId':10,'chrtId':20,'warehouseId':1,'quantity':12,'inWayToClient':0,'inWayFromClient':0}
 with pytest.raises(ValueError):normalize_wb([row,row])


def test_plan_uses_only_dated_confirmed_incoming_and_rounds_to_pack():
 from readonly_mcp.inventory_analysis import recommend
 settings={'daily_demand':'5','lead_days':4,'review_days':7,'safety_days':2,'pack_size':6,
  'incoming':[{'id':'early','units':10,'arrival_date':'2026-11-27'},{'id':'late','units':99,'arrival_date':'2026-12-30'}], 'incoming_complete':True}
 plan=recommend(20,settings,date(2026,11,25),eligible=True)
 assert plan['recommended_units']==36 # 65 - 20 - 10 -> round 35 to 36
 assert plan['incoming_counted_units']==10
 assert plan['stockout_before_arrival'] is False
 assert recommend(0,settings,date(2026,11,25),eligible=False)['recommended_units'] is None


def test_returns_and_undated_transit_are_never_incoming_and_missing_is_not_zero():
 from readonly_mcp.inventory_analysis import recommend
 assert recommend(0,{},date(2026,11,25),eligible=True)['recommended_units'] is None
 base={'daily_demand':'2','lead_days':5,'review_days':7,'safety_days':0,'pack_size':1,'incoming':[], 'incoming_complete':False}
 assert 'incoming_complete' in recommend(0,base,date(2026,11,25),eligible=True)['missing_inputs']
 base['incoming_complete']=True
 assert recommend(None,base,date(2026,11,25),eligible=True)['recommended_units'] is None
 base['incoming']=[{'id':'past','units':10,'arrival_date':'2026-11-24'}]
 assert 'overdue_incoming' in recommend(0,base,date(2026,11,25),eligible=True)['missing_inputs']


def test_observed_speed_does_not_claim_stockout_adjusted_demand_and_discount_stays_separate():
 from readonly_mcp.inventory_analysis import inventory_report
 rnp={'snapshot_id':1,'products':[
  {'sku':'10','article':'a','funnel':{'ordered_units':'14','ordered_rub':'140'},'profit':None,'identity':{'status':'confirmed','kind':'standard'}},
  {'sku':'20','article':None,'funnel':{'ordered_units':'7','ordered_rub':'21'},'profit':None,'identity':{'status':'confirmed','kind':'discounted','parent_sku':'10'}}]}
 source={'rows':[{'sku':'10','scheme':'fbo','available':20,'reserved':2},{'sku':'20','scheme':'fbo','available':1,'reserved':0}], 'observed_from':'2026-11-25T10:00:00Z','observed_to':'2026-11-25T10:01:00Z','quality':{}}
 report=inventory_report('ozon','shop',date(2026,11,16),date(2026,11,22),rnp,source,{})
 row=report['products'][0]
 assert row['calendar_daily_orders']=='2'
 assert row['availability_adjusted_daily_demand'] is None
 assert row['days_cover_at_observed_speed']=='10'
 assert row['plan']['recommended_units'] is None
 assert report['products'][1]['plan']['reason']=='discounted_or_unverified_identity'
 assert report['products'][0]['ordered_units']=='14'
 assert report['abc_profit_status']=='unavailable_incomplete_profit'


def test_ozon_cursor_pagination_does_not_trust_total_and_analytics_is_not_added(monkeypatch):
 import asyncio
 from readonly_mcp.inventory_sources import collect_inventory
 from ozon_mcp import server
 calls=[]
 async def native(spec,**kwargs):
  calls.append((spec.operation_id,kwargs.get('json_body')))
  if spec.operation_id=='ozon_stocks_info':
   if kwargs['json_body'].get('cursor')=='next':return {'ok':True,'data':{'items':[],'cursor':'','total':999}}
   return {'ok':True,'data':{'items':[{'product_id':1,'offer_id':'a','stocks':[{'sku':10,'type':'fbo','present':12,'reserved':2}]}],'cursor':'next'}}
  return {'ok':True,'data':{'items':[{'sku':10,'warehouse_id':1,'available_stock_count':11,'transit_stock_count':5}]}}
 monkeypatch.setattr(server.client,'call_spec',native)
 result=asyncio.run(collect_inventory('ozon'))
 assert result['rows'][0]['available']==10
 assert result['analytics_by_sku']['10']['available_stock_count']==11
 assert calls[1][1]['cursor']=='next'


def test_abc_uses_verified_financial_zero_for_no_transactions_not_missing_sources():
 from readonly_mcp.inventory_analysis import inventory_report
 rnp={'products':[{'sku':'10','funnel':{'ordered_units':'7','ordered_rub':'70'},'profit':{'revenue':'50'},'identity':{'status':'confirmed','kind':'standard'}}], 'inventory_financial_coverage_complete':True}
 source={'rows':[{'sku':'10','scheme':'fbo','available':1},{'sku':'20','scheme':'fbo','available':10}],'observed_from':'2026-11-25T10:00:00Z','observed_to':'2026-11-25T10:00:00Z'}
 report=inventory_report('ozon','shop',date(2026,11,16),date(2026,11,22),rnp,source,{})
 assert report['abc_revenue_status']=='available'
 assert report['products'][0]['abc_revenue']['abc']=='A'
 assert report['products'][1]['abc_revenue']['abc']=='no_activity'
 rnp['inventory_financial_coverage_complete']=False
 assert inventory_report('ozon','shop',date(2026,11,16),date(2026,11,22),rnp,source,{})['abc_revenue_status']=='unavailable_incomplete_revenue'


def test_plan_does_not_assume_missing_incoming_list_is_empty():
 from readonly_mcp.inventory_analysis import recommend
 settings=dict(daily_demand='2',lead_days=3,review_days=7,safety_days=0,pack_size=1,incoming_complete=True)
 assert 'incoming' in recommend(3,settings,date(2026,11,25),eligible=True)['missing_inputs']


def test_dated_arrival_after_initial_stockout_does_not_hide_gap():
 from readonly_mcp.inventory_analysis import recommend
 settings=dict(daily_demand='5',lead_days=4,review_days=7,safety_days=0,pack_size=1,incoming_complete=True,
               incoming=[dict(id='late',units=100,arrival_date='2026-11-28')])
 plan=recommend(5,settings,date(2026,11,25),eligible=True)
 assert plan['recommended_units']==0
 assert plan['stockout_before_arrival'] is True


def test_different_shipment_types_for_one_sku_require_explicit_unit_mapping():
 from readonly_mcp.inventory_analysis import normalize_ozon
 with pytest.raises(ValueError):normalize_ozon([{'offer_id':'a','product_id':1,'stocks':[
  {'sku':10,'type':'fbo','present':12,'reserved':2,'shipment_type':'SHIPMENT_TYPE_GENERAL'},
  {'sku':10,'type':'fbo','present':2,'reserved':0,'shipment_type':'SHIPMENT_TYPE_QUANT'}]}])
