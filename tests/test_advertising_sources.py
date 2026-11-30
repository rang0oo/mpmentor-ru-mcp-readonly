import asyncio
from datetime import date
from readonly_mcp import advertising_sources as source
D=date(2026,11,22)


def test_zero_media_inventory_does_not_require_an_extra_list_request(monkeypatch):
 async def call(operation,**kw):
  if operation=='wb_adv_count':return {'all':0,'adverts':[]}
  if operation=='wb_get_adv_count':return {'all':0,'adverts':[]}
  if operation=='wb_get_adv_upd':return []
  raise AssertionError(operation)
 monkeypatch.setattr(source,'wb_request',call)
 r=asyncio.run(source.collect_wb(D,D,pause=0))
 assert r['control_complete']
 assert r['source']['billed_expense_rub']=='0'


def test_active_media_prevents_claiming_full_account_scope(monkeypatch):
 async def call(operation,**kw):
  if operation=='wb_adv_count':return {'all':0,'adverts':[]}
  if operation=='wb_get_adv_count':return {'all':1}
  if operation=='wb_get_adv_adverts':return [{'advertId':1,'status':9,'createTime':'2026-11-01T00:00:00Z'}]
  if operation=='wb_post_adv_stats':return [{'error':'unavailable'}]
  if operation=='wb_get_adv_upd':return []
  raise AssertionError(operation)
 monkeypatch.setattr(source,'wb_request',call)
 assert not asyncio.run(source.collect_wb(D,D,pause=0))['control_complete']


def test_wb_repeated_upd_number_does_not_drop_distinct_costs(monkeypatch):
 async def call(operation,**kw):
  if operation=='wb_adv_count':return {'all':0,'adverts':[]}
  if operation=='wb_get_adv_count':return {'all':0}
  if operation=='wb_get_adv_upd':
   assert kw['query']['to']=='2026-11-23'
   return [{'updNum':1,'updTime':'2026-11-22T10:00:00+03:00','updSum':2,'currency':'RUB'},
           {'updNum':1,'updTime':'2026-11-22T11:00:00+03:00','updSum':3,'currency':'RUB'}]
 monkeypatch.setattr(source,'wb_request',call)
 r=asyncio.run(source.collect_wb(D,D,pause=0))
 assert r['source']['billed_expense_rub']=='5'
 assert r['controls']=={} # billing is not added to stats


def test_ozon_inventory_pages_are_complete_before_job_planning(monkeypatch):
 async def request(operation,**kwargs):
  if operation.endswith('_expense'):return 'ID;Дата;Название;Расход;Расход бонусов;Расход с абонентского счета\n1;2026-11-22;a;10;0;0\n'
  p=kwargs['query']['page']
  return {'total':'2','list':[{'id':str(p),'advObjectType':'SKU','PaymentType':'CPC'}]}
 monkeypatch.setattr(source,'perf_request',request);monkeypatch.setattr(source,'performance_cabinet',lambda:'shop')
 task=asyncio.run(source.start_ozon(D,D))
 assert len(task['inventory'])==2
 assert task['jobs'][0]['campaign_id']=='1'


def test_order_only_report_without_cabinet_keeps_verified_request_cabinet(monkeypatch):
 from readonly_mcp import rnp,rnp_economics
 from wb_mcp import server
 async def orders(**kwargs):return {'markets':{'WB':{'status':'ok','rows':[{'sku':'10','ordered_rub':100}],'display_truncated':False}}}
 async def sales(*args):return {'rows':{'10':{'sales_rub':'90','realized_rub':'80'}}}
 monkeypatch.setattr(rnp,'get_product_rnp',orders);monkeypatch.setattr(source,'wb_sales',sales)
 monkeypatch.setattr(source,'active_cabinet',lambda market:'shop')
 result=asyncio.run(source.seller_bases('wb',D,D))
 assert result[2]=='shop'
 assert result[0]['10']['realized_rub']=='80'


def test_missing_requested_wb_campaign_withholds_full_control(monkeypatch):
 async def call(operation,**kw):
  if operation=='wb_adv_count':return {'all':1,'adverts':[{'status':11,'advert_list':[{'advertId':1}]}]}
  if operation=='wb_get_adv_fullstats':return []
  if operation=='wb_get_api_advert_v3_adverts':raise ValueError('Metadata unavailable')
  if operation=='wb_get_adv_count':return {'all':0}
  if operation=='wb_get_adv_upd':return []
  raise AssertionError(operation)
 monkeypatch.setattr(source,'wb_request',call)
 r=asyncio.run(source.collect_wb(D,D,pause=0))
 assert not r['control_complete']
 assert r['source']['campaigns_requested']==1
 assert r['source']['campaigns_returned']==0
 assert r['source']['missing_campaign_ids']==[1]


def test_unchanged_pause_and_two_empty_stat_sources_resolve_period_cohort(monkeypatch):
 async def call(operation,**kw):
  if operation=='wb_adv_count':return {'all':1,'adverts':[{'status':11,'advert_list':[{'advertId':1,'changeTime':'2026-10-01T12:00:00.12345+03:00'}]}]}
  if operation=='wb_get_adv_fullstats':return []
  if operation=='wb_get_adv_count':return {'all':0}
  if operation=='wb_get_adv_upd':return [{'advertId':9,'updTime':None,'updSum':2,'currency':'RUB'}]
  if operation=='wb_get_api_advert_v3_adverts':return {'adverts':[{'advertId':1,'status':11,'currency':'RUB',
   'settings':{'paymentType':'cpc'},'timestamps':{'created':'2026-09-01T12:00:00.12345+03:00','updated':'2026-10-01T12:00:00.12345+03:00'}}]}
  if operation=='wb_get_api_advert_v4_fullstats':return {'rows':[]}
  raise AssertionError(operation)
 monkeypatch.setattr(source,'wb_request',call)
 r=asyncio.run(source.collect_wb(D,D,pause=0))
 assert r['control_complete']
 assert r['source']['campaigns_inactive_whole_period']==[1]
 assert r['source']['missing_campaign_ids']==[]
 assert r['source']['billed_expense_rub'] is None
 assert r['source']['billing_inventory_verified']
 assert r['controls']=={} # exclusion is not a fabricated zero SKU operation
