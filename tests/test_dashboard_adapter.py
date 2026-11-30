from datetime import date
from decimal import Decimal
import pytest
from readonly_mcp.business_store import BusinessStore
from readonly_mcp.dashboard_contract import MetricFilters,DashboardData
from readonly_mcp.dashboard_state import component_context

START=date(2026,11,16);END=date(2026,11,22);STAMP='2026-11-25T10:00:00Z'


def fixture(tmp_path,market='ozon'):
 store=BusinessStore(tmp_path/'b.sqlite3');cabinet='shop';ctx=component_context(market,cabinet,START,END,'rnp')
 from readonly_mcp.profit_inputs import profit_context
 pctx=profit_context(market,cabinet,START,END,'business_profit_v1')
 raw=store.save_snapshot({**ctx,'dataset':'rnp_funnel_raw_v1'},{'raw':[{'operation_id':'ozon_analytics_data' if market=='ozon' else 'wb_analytics_funnel'}]},complete=True)
 fraw=store.save_snapshot({**pctx,'dataset':'financial_expenses_raw_v1'},{'rows':[]},complete=True)
 finance=dict(context={**pctx,'dataset':'financial_expenses_v1'},raw_snapshot_id=fraw,retrieved_at=STAMP,
  source={'operation_id':'ozon_finance_accrual_by_day' if market=='ozon' else 'wb_post_api_finance_sales_reports_detailed','pagination_complete':True},
  summary=dict(signed_operations_total='80',final_marketplace_total='80',independent_reconciliation='matched',breakdown_complete=True,provisional=False,
   by_category={'sales':'100','commission':'-20'},by_sku={'10':{'signed_amount':'80','by_category':{'sales':'100','commission':'-20'}}},unallocated={'signed_amount':'0','by_category':{}}))
 fid=store.save_snapshot(finance['context'],finance,complete=True)
 profit=dict(context=pctx,status='needs_inputs',financial_snapshot_id=fid,raw_snapshot_id=fraw,retrieved_at=STAMP,
   summary={'revenue':'100','marketplace_net':'80','profit':None,'sold_cogs':None},by_sku={'10':{'revenue':'100','marketplace_net':'80','cost_complete':False}},
   missing_inputs=['costs'],trade_lines=[dict(sku='10',kind='sale',quantity=1)],questions=[{'kind':'cost','sku':'10'}])
 pid=store.save_snapshot(pctx,profit,complete=True)
 history=[dict(date_from=str(START),date_to=str(END),complete=True,rows={'10':{'sku':'10','article':'a','name':'Native','ordered_units':'2','ordered_rub':'200'}})]
 rnp=dict(context=ctx,status='saved_partial',source_retrieved_at=STAMP,retrieved_at=STAMP,raw_snapshot_id=raw,history=history,
  products=[dict(sku='10',article='a',name='Native',funnel={'ordered_units':'2','ordered_rub':'200'},profit=profit['by_sku']['10'])],
  component_snapshot_ids={'profit':pid,'advertising':None},quality={'funnel_status':'unavailable_or_schema_mismatch'},summary={'ordered_units':'2','ordered_rub':'200','financial_net_sales_rub':'100','profit':None})
 rid=store.save_snapshot(ctx,rnp,complete=True)
 components={'ozon:current:rnp':dict(status='saved_partial',snapshot_id=rid,market=market,cabinet=cabinet,date_from=str(START),date_to=str(END),kind='rnp')}
 return store,components,rid


def test_adapter_resolves_exact_sources_and_does_not_hide_orders_when_extras_missing(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 store,components,_=fixture(tmp_path)
 report=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(),False)
 doc=DashboardData.model_validate(report['data'])
 values={r.metric_id:r for r in doc.metrics if r.context.scope=='cabinet'}
 assert values['ordered_units'].value=='2';assert values['net_revenue'].value=='100'
 assert values['commission'].value=='20';assert values['net_profit'].value is None
 assert values['roi_percent'].value is None
 assert values['ordered_units'].source_refs[0].record_id>0
 assert report['view']['markets']['ozon']['current']['products'][0]['sku']=='10'


def test_foreign_snapshot_id_cannot_be_read_as_this_cabinet(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 store,components,_=fixture(tmp_path)
 report=assemble_dashboard(store,{'ozon':'other'},START,END,components,MetricFilters(),False)
 values=report['data']['metrics']
 assert all(v['value'] is None for v in values)


def test_exact_article_filter_preserves_unknown_shared_profit(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 store,components,_=fixture(tmp_path)
 report=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(seller_articles=['a']),False)
 values={r['metric_id']:r for r in report['data']['metrics'] if r['context']['scope']=='selection'}
 assert values['ordered_amount']['value']=='200'
 assert values['net_profit']['value'] is None
 report=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(brands=['unknown']),False)
 assert all(r['value'] is None for r in report['data']['metrics'] if r['context']['scope']=='selection')


def complete_profit(store,components):
 from readonly_mcp.profit_analysis import calculate_profit
 from readonly_mcp.profit_inputs import profit_context
 ctx=profit_context('ozon','shop',START,END,'business_profit_v1')
 store.save_settings('ozon','shop',costs=[dict(article='a',sku='10',amount='20',effective_from='2026-01-01')],tax=dict(regime='income_minus_expenses',rate_percent='15',vat_percent='0',effective_from='2026-01-01'))
 rctx=component_context('ozon','shop',START,END,'rnp');r=store.latest_snapshot(rctx)['payload'];old=store.snapshot_by_id(r['component_snapshot_ids']['profit'],ctx)['payload']
 finance=store.snapshot_by_id(old['financial_snapshot_id'],{**ctx,'dataset':'financial_expenses_v1'})['payload']
 values=dict(expenses=[],returns=[],taxes=[dict(id='tax',kind='income',amount='10',sku=None)],expenses_complete=True,taxes_complete=True,source='user_chat')
 iid=store.save_snapshot({**ctx,'dataset':'profit_inputs_v1'},values,complete=True)
 lines=[dict(line_id='sale',sku='10',article='a',date=str(END),quantity=1,kind='sale')]
 p=calculate_profit(finance,lines,store,values);p.update(context=ctx,financial_snapshot_id=old['financial_snapshot_id'],raw_snapshot_id=old['raw_snapshot_id'],profit_inputs_snapshot_id=iid,trade_lines=lines,retrieved_at=STAMP)
 pid=store.save_snapshot(ctx,p,complete=True);r['component_snapshot_ids']['profit']=pid
 rid=store.save_snapshot(rctx,r,complete=True);components['ozon:current:rnp']['snapshot_id']=rid


def test_profit_uses_exact_input_revisions_not_later_costs(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 store,components,_=fixture(tmp_path);complete_profit(store,components)
 store.save_settings('ozon','shop',costs=[dict(article='a',sku='10',amount='100',effective_from='2026-01-01')])
 r=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(),False)
 values={m['metric_id']:m for m in r['data']['metrics']}
 assert values['net_profit']['value']=='50'
 assert values['sold_cogs']['value']=='20'
 assert values['gross_profit']['value']=='80'
 assert any(ref['record_type']=='input_revision' for ref in values['net_profit']['source_refs'])
 selection=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(skus=['10']),False)
 assert next(m for m in selection['data']['metrics'] if m['metric_id']=='net_profit')['value'] is None


def test_inventory_cells_do_not_trust_a_foreign_raw_snapshot(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 store,components,rid=fixture(tmp_path)
 ctx=component_context('ozon','shop',START,END,'inventory')
 foreign=store.save_snapshot({**ctx,'cabinet':'other','dataset':'inventory_sources_v1'},dict(rows=[dict(sku='10',scheme='fbo',available=999)],quality={'primary_source_complete':True},observed_to=STAMP),complete=True)
 inv=dict(status='saved_partial',source_snapshot_id=foreign,source_rnp_snapshot_id=rid,products=[dict(sku='10',available_primary=999)])
 iid=store.save_snapshot(ctx,inv,complete=True)
 components['ozon:current:inventory']=dict(status='saved_partial',snapshot_id=iid)
 report=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(),False)
 assert report['view']['markets']['ozon']['current']['products'][0]['available'] is None


def test_gross_profit_is_recomputed_from_verified_inputs(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 from readonly_mcp.profit_inputs import profit_context
 store,components,_=fixture(tmp_path);complete_profit(store,components)
 rctx=component_context('ozon','shop',START,END,'rnp');r=store.latest_snapshot(rctx)['payload']
 ctx=profit_context('ozon','shop',START,END,'business_profit_v1')
 p=store.snapshot_by_id(r['component_snapshot_ids']['profit'],ctx)['payload']
 p['summary']['gross_profit']='999'
 r['component_snapshot_ids']['profit']=store.save_snapshot(ctx,p,complete=True)
 components['ozon:current:rnp']['snapshot_id']=store.save_snapshot(rctx,r,complete=True)
 report=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(),False)
 assert next(m for m in report['data']['metrics'] if m['metric_id']=='gross_profit')['value'] is None


def test_stock_clock_uses_primary_read_not_later_diagnostic_call(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 store,components,rid=fixture(tmp_path);ctx=component_context('ozon','shop',START,END,'inventory')
 source=dict(rows=[dict(sku='10',scheme='fbo',available=5,reserved=1)],quality={'primary_source_complete':True},observed_to='2026-11-26T00:01:00Z',raw=[
  dict(operation='ozon_stocks_info',observed_at='2026-11-25T10:00:00Z'),dict(operation='ozon_post_v1_analytics_stocks',observed_at='2026-11-26T00:01:00Z')])
 sid=store.save_snapshot({**ctx,'dataset':'inventory_sources_v1'},source,complete=True)
 iid=store.save_snapshot(ctx,dict(status='saved_partial',source_snapshot_id=sid,source_rnp_snapshot_id=rid,products=[dict(sku='10',available_primary=5)]),complete=True)
 components['ozon:current:inventory']={'status':'saved_partial','snapshot_id':iid}
 report=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(),False)
 stock=next(m for m in report['data']['metrics'] if m['metric_id']=='available_stock')
 assert stock['value']=='5';assert stock['as_of']=='2026-11-25T10:00:00Z'


def test_balance_metrics_use_exact_dated_local_book_and_stay_cabinet_scoped(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 from readonly_mcp.valuation_inputs import ValuationBook,BalanceEntry,book_context
 store,components,_=fixture(tmp_path)
 rows=[dict(id='bank',date=str(END),category='cash',amount='100',evidence_id='bank',description='Bank',allocation_note='Only this cabinet'),dict(id='debt',date=str(END),category='liabilities',amount='30',evidence_id='debt',description='Debt',allocation_note='Only this cabinet')]
 book=ValuationBook(entries=[BalanceEntry(**r) for r in rows],complete_categories=['cash','receivables','inventory','other_assets','liabilities'],no_overlap_confirmed=True)
 sid=store.save_snapshot(book_context('ozon','shop',END),dict(book=book.model_dump(mode='json')),complete=True)
 report=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(),False)
 doc=DashboardData.model_validate(report['data']);values={r.metric_id:r for r in doc.metrics}
 assert values['cash'].value=='100' and values['business_value'].value=='70'
 assert values['cash'].as_of==str(END) and values['cash'].as_of_precision=='day'
 assert values['cash'].source_refs[0].record_id==sid
 filtered=assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(skus=['10']),False)
 assert next(r for r in filtered['data']['metrics'] if r['metric_id']=='business_value')['value'] is None


def test_forecast_is_shown_as_estimate_and_tampering_is_rejected(tmp_path):
 from readonly_mcp.dashboard_adapter import assemble_dashboard
 from readonly_mcp.profit_analysis import calculate_profit
 from readonly_mcp.profit_inputs import profit_context
 store,components,_=fixture(tmp_path)
 store.save_settings('ozon','shop',costs=[dict(article='a',sku='10',amount='20',effective_from='2026-01-01')],tax=dict(regime='income_minus_expenses',rate_percent='15',vat_percent='0',effective_from='2026-01-01'))
 ctx=profit_context('ozon','shop',START,END,'business_profit_v1');rctx=component_context('ozon','shop',START,END,'rnp');r=store.latest_snapshot(rctx)['payload'];old=store.snapshot_by_id(r['component_snapshot_ids']['profit'],ctx)['payload'];finance=store.snapshot_by_id(old['financial_snapshot_id'],{**ctx,'dataset':'financial_expenses_v1'})['payload']
 lines=[dict(line_id='s',sku='10',article='a',date=str(END),quantity=1,kind='sale')]
 p=calculate_profit(finance,lines,store,{});p.update(context=ctx,financial_snapshot_id=old['financial_snapshot_id'],raw_snapshot_id=old['raw_snapshot_id'],trade_lines=lines,profit_inputs_snapshot_id=None,retrieved_at=STAMP)
 def assemble():
  pid=store.save_snapshot(ctx,p,complete=True);r['component_snapshot_ids']['profit']=pid;rid=store.save_snapshot(rctx,r,complete=True);components['ozon:current:rnp']['snapshot_id']=rid
  return assemble_dashboard(store,{'ozon':'shop'},START,END,components,MetricFilters(),False)
 result=assemble();m={x['metric_id']:x for x in result['data']['metrics']}
 assert m['estimated_profit']['value']=='51.00' and m['estimated_profit']['status']=='estimated'
 assert m['net_profit']['value'] is None
 assert result['view']['markets']['ozon']['current']['forecast']['margin_percent']==51
 assert result['view']['markets']['ozon']['current']['products'][0]['forecast_profit']=='51.00'
 assert result['view']['markets']['ozon']['current']['products'][0]['forecast_margin']==51
 p['forecast']['by_sku']['10']['shared_load']='8'
 altered=assemble();assert altered['view']['markets']['ozon']['current']['products'][0]['forecast_profit'] is None
 p['forecast']['by_sku']['10']['shared_load']='9.00'
 p['forecast']['profit']='52'
 result=assemble();m={x['metric_id']:x for x in result['data']['metrics']}
 assert m['estimated_profit']['value'] is None and result['view']['markets']['ozon']['current']['forecast'] is None
