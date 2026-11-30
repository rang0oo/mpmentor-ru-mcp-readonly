from copy import deepcopy
from datetime import date
from decimal import Decimal
import pytest
from readonly_mcp.advertising_finance import build_bridge

START='2026-11-16';END='2026-11-22'

def fixture(market='wb'):
 context=dict(market=market,cabinet='shop',date_from=START,date_to=END,currency='RUB')
 ad=dict(context={**context,'dataset':'advertising_report_v1','date_basis':'advertising_statistics_MSK'},retrieved_at='2026-11-25T10:00:00Z',summary=dict(expense_rub='100',control_complete=True,control_reconciliation_complete=True,confirmed_shared_expense_rub='0',unmatched_expense_rub='0',reported_component_difference_rub='-0.02'))
 raw=[dict(reportId=1,reportType=1,rrdId=1,rrDate=START,deduction='120',bonusTypeName='Оказание услуг «WB Продвижение», документ №123')]
 op=dict(operation_id='1:1:1',date=START,entries=[dict(category='deductions',signed_amount='-120',sku=None,source_field='deduction')])
 if market=='ozon':
  raw=[dict(accrual_id='a',date=START)]
  op=dict(operation_id='a',date=START,entries=[dict(category='advertising',signed_amount='-120',sku=None,source_field='non_item_fee:PayPerClick')])
 cat=op['entries'][0]['category']
 fin=dict(context={**context,'dataset':'financial_expenses_v1','date_basis':'rrDate' if market=='wb' else 'accrual_date'},retrieved_at='2026-11-25T09:00:00Z',operations=[op],summary=dict(independent_reconciliation='matched',breakdown_complete=True,final_marketplace_total='-120',signed_operations_total='-120',by_category={cat:'-120'},unallocated={'by_category':{cat:'-120'}}))
 return ad,fin,dict(rows=raw)


def test_wb_keeps_bases_separate_and_only_builds_non_additive_comparison():
 ad,fin,raw=fixture();original=deepcopy(fin);r=build_bridge(ad,fin,raw)
 assert r['status']=='difference_present'
 assert r['summary']['financial_advertising_rub']=='120'
 assert r['summary']['statistics_advertising_rub']=='100'
 assert r['summary']['financial_minus_statistics_rub']=='20'
 assert r['comparison_only']['original_marketplace_net']=='-120'
 assert r['comparison_only']['marketplace_net_on_statistics_basis']=='-100'
 assert r['comparison_only']['applied_to_profit'] is False
 assert r['financial_lines'][0]['recognition_date']==START
 assert r['financial_lines'][0]['date_basis']=='rrDate'
 assert r['summary']['statistics_component_difference_rub']=='-0.02'
 assert fin==original


def test_unknown_wb_deduction_is_not_assumed_advertising_even_for_small_amount():
 ad,fin,raw=fixture();raw['rows'][0]['bonusTypeName']='Другие услуги'
 r=build_bridge(ad,fin,raw)
 assert r['summary']['known_financial_advertising_rub']=='0'
 assert r['summary']['financial_advertising_rub'] is None
 assert r['summary']['unclassified_deduction_absolute_rub']=='120'
 assert r['comparison_only']['marketplace_net_on_statistics_basis'] is None
 assert r['unclassified_deductions'][0]['expense_rub']=='120'


def test_ozon_credits_preserve_their_sign_and_are_not_added_twice():
 ad,fin,raw=fixture('ozon');fin['operations'].append(dict(operation_id='b',date=END,entries=[dict(category='advertising',signed_amount='20',sku=None,source_field='non_item_fee:PayPerClick')]))
 raw['rows'].append(dict(accrual_id='b',date=END));fin['summary'].update(final_marketplace_total='-100',signed_operations_total='-100',by_category={'advertising':'-100'})
 r=build_bridge(ad,fin,raw)
 assert r['status']=='matched';assert r['summary']['financial_advertising_rub']=='100'
 assert r['financial_lines'][1]['expense_rub']=='-20'
 assert r['financial_lines'][1]['effect']=='credit_or_correction'
 assert r['comparison_only']['marketplace_net_on_statistics_basis']=='-100'


def test_unknown_financial_completeness_and_missing_statistics_withhold_difference():
 ad,fin,raw=fixture();fin['summary']['independent_reconciliation']='mismatch'
 r=build_bridge(ad,fin,raw);assert r['summary']['financial_advertising_rub'] is None
 assert r['summary']['financial_minus_statistics_rub'] is None
 ad['summary']['expense_rub']=None;r=build_bridge(ad,fin,raw)
 assert r['summary']['statistics_advertising_rub'] is None


def test_context_duplicate_or_missing_source_identity_cannot_be_joined():
 ad,fin,raw=fixture();fin['context']['cabinet']='another'
 with pytest.raises(ValueError):build_bridge(ad,fin,raw)
 ad,fin,raw=fixture();raw['rows'].append(deepcopy(raw['rows'][0]))
 with pytest.raises(ValueError):build_bridge(ad,fin,raw)
 ad,fin,raw=fixture();raw['rows']=[]
 with pytest.raises(ValueError):build_bridge(ad,fin,raw)


def test_wb_billing_history_is_a_third_overlapping_view_not_an_extra_cost():
 ad,fin,raw=fixture();ad['source']={'billing_status':'read_separately_not_added','billed_expense_rub':'110'}
 r=build_bridge(ad,fin,raw,dict(billing_history=[dict(updNum=1,advertId=1,updTime=START+'T12:00:00+03:00',updSum=110,currency='RUB')],stats=[]))
 assert r['billing']['expense_rub']=='110'
 assert r['billing']['added_to_financial_expenses'] is False
 assert r['summary']['financial_advertising_rub']=='120'
 assert r['daily'][0]['billing_expense_rub']=='110'
 assert r['comparison_only']['marketplace_net_on_statistics_basis']=='-100'


def test_daily_statistics_residual_is_not_distributed_to_calendar_days():
 ad,fin,raw=fixture();ad['summary']['expense_rub']='100.01'
 r=build_bridge(ad,fin,raw,dict(stats=[{'advertId':1,'days':[{'date':START,'sum':'100'}]}],media={'complete':True,'fragments':[]}))
 assert r['statistics_daily']['account_minus_days_rub']=='0.01'
 assert r['daily'][0]['statistics_expense_rub']=='100'
 assert r['summary']['statistics_advertising_rub']=='100.01'


def test_missing_finance_is_unknown_and_cannot_generate_a_zero_profit():
 ad,_,_=fixture();r=build_bridge(ad,None,None)
 assert r['status']=='needs_financial_source'
 assert r['summary']['financial_advertising_rub'] is None
 assert r['comparison_only']['marketplace_net_on_statistics_basis'] is None


def test_unknown_deductions_with_opposite_signs_still_block_classification():
 ad,fin,raw=fixture();raw['rows'][0]['bonusTypeName']='Неизвестно'
 second=deepcopy(raw['rows'][0]);second.update(rrdId=2,deduction='-120');raw['rows'].append(second)
 fin['operations'].append(dict(operation_id='1:1:2',date=START,entries=[dict(category='deductions',signed_amount='120',sku=None,source_field='deduction')]))
 fin['summary'].update(final_marketplace_total='0',signed_operations_total='0')
 r=build_bridge(ad,fin,raw)
 assert r['summary']['unclassified_deduction_net_rub']=='0'
 assert r['summary']['unclassified_deduction_absolute_rub']=='240'
 assert r['summary']['financial_advertising_rub'] is None


def test_invalid_optional_billing_does_not_destroy_main_financial_comparison():
 ad,fin,raw=fixture();ad['source']={'billing_status':'read_separately_not_added','billed_expense_rub':'220'}
 row=dict(updNum=1,advertId=1,updTime=START+'T12:00:00+03:00',updSum=110,currency='RUB')
 r=build_bridge(ad,fin,raw,dict(billing_history=[row,row],stats=[]))
 assert r['status']=='difference_present';assert r['summary']['financial_minus_statistics_rub']=='20'
 assert r['billing']['status']=='unavailable';assert r['billing']['expense_rub'] is None


def test_billing_uses_msk_boundary_but_financial_date_is_unchanged():
 ad,fin,raw=fixture();ad['source']={'billing_status':'read_separately_not_added','billed_expense_rub':'110'}
 r=build_bridge(ad,fin,raw,dict(billing_history=[dict(updNum=1,advertId=1,updTime='2026-11-15T21:10:00Z',updSum=110,currency='RUB')]))
 assert r['billing']['lines'][0]['recognition_date']=='2026-11-16'
 assert r['financial_lines'][0]['recognition_date']==START


def test_loader_uses_exact_financial_snapshot_instead_of_silently_joining_latest(tmp_path):
 from readonly_mcp.advertising_finance import load_bridge
 from readonly_mcp.business_store import BusinessStore
 store=BusinessStore(tmp_path/'test.sqlite3');ad,fin,raw=fixture();fc=fin['context']
 raw_id=store.save_snapshot({**fc,'dataset':'financial_expenses_raw_v1'},raw,complete=True);fin['raw_snapshot_id']=raw_id
 first=store.save_snapshot(fc,fin,complete=True)
 newer=deepcopy(fin);newer_raw=deepcopy(raw);newer_raw['rows'][0]['deduction']='130'
 newer['raw_snapshot_id']=store.save_snapshot({**fc,'dataset':'financial_expenses_raw_v1'},newer_raw,complete=True)
 newer['operations'][0]['entries'][0]['signed_amount']='-130';newer['summary'].update(final_marketplace_total='-130',signed_operations_total='-130')
 store.save_snapshot(fc,newer,complete=True)
 explicit=load_bridge(store,ad,first);assert explicit['summary']['financial_advertising_rub']=='120'
 assert explicit['snapshot_ids']['financial']==first
 assert load_bridge(store,ad)['summary']['financial_advertising_rub']=='130'


def test_compact_bridge_does_not_mutate_full_snapshot():
 from readonly_mcp.advertising_finance import display_bridge
 ad,fin,raw=fixture();full=build_bridge(ad,fin,raw);original=deepcopy(full)
 compact=display_bridge(full,False)
 assert 'financial_lines' not in compact;assert 'financial_lines' in full
 assert 'lines' not in compact['billing'];assert full==original


def test_rnp_attaches_bridge_and_saved_export_do_not_rebuild_sources(monkeypatch,tmp_path):
 import json
 from pathlib import Path
 from readonly_mcp.business_store import BusinessStore
 from readonly_mcp import pulse_report
 from test_pulse_report import setup,call
 setup(monkeypatch,tmp_path);ad,fin,raw=fixture();store=BusinessStore()
 fin['raw_snapshot_id']=store.save_snapshot({**fin['context'],'dataset':'financial_expenses_raw_v1'},raw,complete=True)
 ident=store.save_snapshot(fin['context'],fin,complete=True)
 async def ads(*args,**kwargs):return {**ad,'status':'saved','products':[]}
 async def profit(*args,**kwargs):return dict(context={k:fin['context'][k] for k in ('market','cabinet','date_from','date_to','currency')},status='needs_inputs',financial_snapshot_id=ident,summary={'profit':None},by_sku={})
 monkeypatch.setattr(pulse_report,'business_advertising',ads);monkeypatch.setattr(pulse_report,'business_profit',profit)
 result=call(include_details=True)
 assert result['financial_bridge']['summary']['financial_advertising_rub']=='120'
 assert result['quality']['advertising_financial_bridge_status']=='difference_present'
 def forbidden(*args,**kwargs):raise AssertionError('Rebuilt saved sources')
 monkeypatch.setattr(pulse_report,'load_bridge',forbidden)
 saved=call('saved');assert saved['financial_bridge']['summary']==result['financial_bridge']['summary']
 exported=json.loads(Path(call('export')['path']).read_text())
 assert exported['financial_bridge']['financial_lines']==result['financial_bridge']['financial_lines']


def test_ozon_does_not_pretend_wb_billing_history_is_a_missing_ozon_source():
 ad,fin,raw=fixture('ozon');r=build_bridge(ad,fin,raw)
 assert r['billing']['status']=='not_applicable'
 assert r['billing']['date_basis'] is None


def test_incomplete_statistics_show_known_subtotal_without_confirming_difference():
 ad,fin,raw=fixture();ad['summary'].update(expense_rub=None,known_expense_rub='90',control_complete=False)
 r=build_bridge(ad,fin,raw)
 assert r['summary']['known_statistics_advertising_rub']=='90'
 assert r['summary']['statistics_advertising_rub'] is None
 assert r['summary']['financial_minus_statistics_rub'] is None


def test_different_dates_are_not_reported_as_a_proven_cause():
 ad,fin,raw=fixture();r=build_bridge(ad,fin,raw)
 assert r['summary']['unexplained_difference_rub']=='20'
 assert r['summary']['difference_cause_confirmed'] is False


def test_gross_charges_and_credits_are_visible_beside_net_advertising():
 ad,fin,raw=fixture('ozon');fin['operations'].append(dict(operation_id='b',date=END,entries=[dict(category='advertising',signed_amount='20',sku=None,source_field='non_item_fee:PayPerClick')]))
 raw['rows'].append(dict(accrual_id='b',date=END));fin['summary'].update(final_marketplace_total='-100',signed_operations_total='-100')
 r=build_bridge(ad,fin,raw)
 assert r['summary']['known_financial_gross_charges_rub']=='120'
 assert r['summary']['known_financial_credits_or_corrections_rub']=='20'
 assert r['summary']['known_financial_advertising_rub']=='100'


def test_advertising_refresh_freezes_bridge_version_for_saved_and_export(monkeypatch,tmp_path):
 import asyncio,json
 from pathlib import Path
 from readonly_mcp import advertising_report
 from readonly_mcp.business_store import BusinessStore
 monkeypatch.setenv('MARKETPLACE_MCP_HOME',str(tmp_path));monkeypatch.setattr(advertising_report,'active_cabinet',lambda market:'shop')
 ad,fin,raw=fixture();store=BusinessStore();fc=fin['context']
 fin['raw_snapshot_id']=store.save_snapshot({**fc,'dataset':'financial_expenses_raw_v1'},raw,complete=True)
 first=store.save_snapshot(fc,fin,complete=True)
 async def collect(*args):return dict(controls={'1':'100'},fragments=[dict(campaign_id='1',scope='wb_fullstats',expense_rub='100',products=[dict(sku='10',expense_rub='100')])],control_complete=True,source={},raw=dict(stats=[dict(advertId=1,days=[dict(date=START,sum='100')])],media={'complete':True,'fragments':[]}),clusters={'status':'ok'})
 async def bases(*args):return {'10':{'ordered_rub':'200','sales_rub':'180','realized_rub':'160'}},True,'shop'
 monkeypatch.setattr(advertising_report,'collect_wb',collect);monkeypatch.setattr(advertising_report,'seller_bases',bases)
 def call(action):return asyncio.run(advertising_report.business_advertising(action,'wb',date.fromisoformat(START),date.fromisoformat(END),include_details=True))
 result=call('refresh');assert result['financial_bridge']['snapshot_ids']['financial']==first
 assert result['financial_bridge']['summary']['financial_advertising_rub']=='120'
 newer=deepcopy(fin);newer['retrieved_at']='2026-11-25T11:00:00Z';store.save_snapshot(fc,newer,complete=True)
 saved=call('saved');assert saved['financial_bridge']==result['financial_bridge']
 exported=json.loads(Path(call('export')['path']).read_text());assert exported['financial_bridge']==result['financial_bridge']
