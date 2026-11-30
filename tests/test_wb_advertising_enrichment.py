import asyncio
from datetime import date
from readonly_mcp.wb_advertising_enrichment import collect_media,collect_clusters,resolve_missing
D=date(2026,11,22)


def test_active_media_uses_array_body_and_keeps_entire_banner_cost_shared():
 async def request(operation,**kw):
  if operation=='wb_get_adv_count':return {'all':1}
  if operation=='wb_get_adv_adverts':return [{'advertId':1,'status':6,'createTime':'2026-11-01T00:00:00+03:00'}]
  if operation=='wb_post_adv_stats':
   assert kw['body']==[{'id':1,'dates':[str(D)]}]
   return [{'dates':[str(D)],'stats':[{'item_id':5,'expenses':10,'views':100,'clicks':2,'atbs':0,'orders':0,
      'daily_stats':[{'date':str(D)+'T00:00:00+03:00','app_type_stats':[{'app_type':1,'stats':[{'price':10,'views':100,'clicks':2,'atbs':0,'orders':0}]}]}]}]}]
  raise AssertionError(operation)
 r=asyncio.run(collect_media(request,D,D,profile_currency='RUB'))
 assert r['complete']
 assert r['controls']=={'media:1':'10'}
 assert r['fragments'][0]['products']==[]


def test_cluster_expenses_are_compared_to_parent_not_added():
 fragments=[{'campaign_id':'1','scope':'wb_fullstats','products':[{'sku':'10','expense_rub':'100'}]}]
 async def request(operation,**kw):
  assert kw['body']['items']==[{'advertId':1,'nmId':10}]
  return {'items':[{'advertId':1,'nmId':10,'dailyStats':[{'date':str(D),'stat':{
   'normQuery':'x','spend':20,'clicks':2,'currency':'RUB'}}]}]}
 r=asyncio.run(collect_clusters(request,fragments,D,D,pause=0))
 assert r['status']=='ok'
 assert r['coverage'][0]['parent_expense_rub']=='100'
 assert r['coverage'][0]['reported_cluster_expense_rub']=='20'
 assert r['coverage'][0]['outside_reported_clusters_rub']=='80'


def test_billed_charge_blocks_inactive_exclusion_even_when_two_stats_empty():
 async def request(operation,**kw):
  if operation=='wb_get_api_advert_v3_adverts':return {'adverts':[{'advertId':1,'status':11,'currency':'RUB',
   'settings':{'paymentType':'cpc'},'timestamps':{'created':'2026-01-01T00:00:00+03:00','updated':'2026-01-02T00:00:00+03:00'}}]}
  if operation=='wb_get_api_advert_v4_fullstats':return {'rows':[]}
  raise AssertionError(operation)
 r=asyncio.run(resolve_missing(request,{1},{1},D,D,billed_ids={1},billing_verified=True))
 assert r['unresolved']==[1]
 assert r['inactive']==[]
