from datetime import date
from decimal import Decimal
import pytest
from readonly_mcp.wb_advertising_details import parse_media_stats,parse_clusters,identify_inactive
D=date(2026,11,22)


def media():
 return [{'dates':[str(D)],'stats':[{'item_id':5,'expenses':100,'all_budget':500,'price':100,
  'views':1000,'clicks':10,'atbs':2,'orders':1,'daily_stats':[{'date':str(D)+'T00:00:00+03:00',
  'app_type_stats':[{'app_type':1,'stats':[{'price':40,'views':400,'clicks':4,'atbs':1,'orders':1}]},
                    {'app_type':32,'stats':[{'price':60,'views':600,'clicks':6,'atbs':1,'orders':0}]}]}]}]}]


def test_media_expenses_budget_price_and_daily_stats_are_not_added_together():
 r=parse_media_stats(media(),1,D,D,profile_currency='RUB')
 assert r['campaign_id']=='media:1'
 assert r['expense_rub']=='100'
 assert r['products']==[]
 assert r['metrics']['ctr_percent']==1
 assert Decimal(r['metrics']['cpc_rub'])==10
 assert r['shared_scope'] is True


def test_media_wrong_echo_dates_duplicate_banner_currency_and_daily_gap_rejected():
 m=media();m[0]['dates']=['2026-11-21']
 with pytest.raises(ValueError):parse_media_stats(m,1,D,D,profile_currency='RUB')
 m=media();m[0]['stats'].append(m[0]['stats'][0])
 with pytest.raises(ValueError):parse_media_stats(m,1,D,D,profile_currency='RUB')
 with pytest.raises(ValueError):parse_media_stats(media(),1,D,D,profile_currency=None)
 m=media();m[0]['stats'][0]['expenses']=200
 with pytest.raises(ValueError):parse_media_stats(m,1,D,D,profile_currency='RUB')


def test_media_not_found_is_not_zero_spend():
 with pytest.raises(ValueError):parse_media_stats([{'error':'not found'}],1,D,D,profile_currency='RUB')


def test_clusters_optional_views_are_unknown_and_duplicate_identity_rejected():
 data={'items':[{'advertId':1,'nmId':10,'dailyStats':[{'date':str(D),'stat':{
  'normQuery':'игрушки','spend':20,'clicks':4,'orders':1,'shks':1,'atbs':2,'avgPos':3,'currency':'RUB'}}]}]}
 r=parse_clusters(data,{(1,10)},D,D)
 assert r['rows'][0]['views'] is None
 assert r['rows'][0]['ctr_percent'] is None
 assert Decimal(r['rows'][0]['cpc_rub'])==5
 assert r['summary']['expense_rub']=='20'
 data['items'][0]['dailyStats'].append(data['items'][0]['dailyStats'][0])
 with pytest.raises(ValueError):parse_clusters(data,{(1,10)},D,D)
 with pytest.raises(ValueError):parse_clusters(data,{(2,10)},D,D)


def test_inactive_requires_both_empty_sources_and_unchanged_pause_before_period():
 meta={'adverts':[{'advertId':1,'status':11,'currency':'RUB','settings':{'paymentType':'cpc'},
   'timestamps':{'created':'2026-11-01T00:00:00+03:00','updated':'2026-11-10T00:00:00+03:00'},'nms':[{'nmId':10}]}],'next':''}
 r=identify_inactive({1},meta,{'rows':[]},D)
 assert r['inactive']==[1]
 assert r['unresolved']==[]
 assert identify_inactive({1},meta,{'rows':[{'advertId':1}]},D)['unresolved']==[1]
 meta['adverts'][0]['timestamps']['updated']='2026-11-22T01:00:00+03:00'
 assert identify_inactive({1},meta,{'rows':[]},D)['unresolved']==[1]


def test_omitted_media_conversion_counters_do_not_hide_verified_expenses_or_become_zero():
 value=media();banner=value[0]['stats'][0]
 del banner['atbs'];del banner['orders']
 for app in banner['daily_stats'][0]['app_type_stats']:
  for row in app['stats']:del row['atbs'];del row['orders']
 del banner['daily_stats'][0]['app_type_stats'][1]['stats'][0]['clicks']
 r=parse_media_stats(value,1,D,D,profile_currency='RUB')
 assert r['expense_rub']=='100'
 assert r['metrics']['clicks']=='10' # explicit scoped banner total, not imputed child count
 assert r['metrics']['attributed_orders'] is None
 assert r['metrics']['cpo_rub'] is None
 assert r['days'][1]['clicks'] is None


def test_acknowledged_pair_without_daily_stats_means_no_reported_clusters_not_zero_sku_cost():
 r=parse_clusters({'items':[{'advertId':1,'nmId':10}]},{(1,10)},D,D)
 assert r['rows']==[]
 assert r['summary']['pairs_returned']==1
 assert r['summary']['expense_rub']=='0'
