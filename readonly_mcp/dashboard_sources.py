"""Resolve exact same-cabinet source snapshots; never substitute an unrelated latest report."""
from datetime import date
from readonly_mcp.dashboard_state import component_context
from readonly_mcp.profit_inputs import profit_context
from readonly_mcp.dashboard_contract import SourceRef
from readonly_mcp.marketplace_time import parse_timestamp
from decimal import Decimal


def native_paths(market,operations,performance=False):
    if performance:
        from ozon_perf_mcp import server
    elif market=='wb':
        from wb_mcp import server
    else:
        from ozon_mcp import server
    paths=[]
    for operation in operations:
        spec=server.catalog.get(operation)
        if spec is None or spec.safety!='read':raise ValueError('Unverified read-only source method')
        paths.append(spec.path)
    return paths


class NativeBundle:
    def __init__(self,store,market,cabinet,start,end,components,period):
        self.store=store;self.market=market;self.cabinet=cabinet;self.start=start;self.end=end
        self.records={};self.rnp={};self.profit={};self.finance={};self.ad={};self.inventory={};self.stock={}
        self.period=period
        for kind in ('rnp','inventory'):
            entry=components.get(f'{market}:{period}:{kind}',{})
            if entry.get('status') not in ('saved','saved_partial','fallback'):continue
            ctx=component_context(market,cabinet,start,end,kind)
            saved=store.snapshot_by_id(entry.get('snapshot_id'),ctx)
            if saved:self.records[kind]=(saved,ctx);setattr(self,kind,saved['payload'])
        if self.rnp:
            ctx=component_context(market,cabinet,start,end,'rnp')
            self.load('funnel',self.rnp.get('raw_snapshot_id'),{**ctx,'dataset':'rnp_funnel_raw_v1'})
            pctx=profit_context(market,cabinet,start,end,'business_profit_v1')
            self.load('profit',self.rnp.get('component_snapshot_ids',{}).get('profit'),pctx)
            if self.profit:
                self.load('finance',self.profit.get('financial_snapshot_id'),{**pctx,'dataset':'financial_expenses_v1'})
                if self.finance:self.load('finance_raw',self.finance.get('raw_snapshot_id'),{**pctx,'dataset':'financial_expenses_raw_v1'})
            actx=dict(market=market,cabinet=cabinet,dataset='advertising_report_v1',date_from=str(start),date_to=str(end),date_basis='advertising_statistics_MSK',currency='RUB')
            self.load('ad',self.rnp.get('component_snapshot_ids',{}).get('advertising'),actx)
            if self.ad:self.load('ad_raw',self.ad.get('raw_snapshot_id'),{**actx,'dataset':'advertising_raw_v1'})
        if self.inventory:
            ctx=component_context(market,cabinet,start,end,'inventory')
            self.load('stock',self.inventory.get('source_snapshot_id'),{**ctx,'dataset':'inventory_sources_v1'})

    def load(self,name,identifier,ctx):
        saved=self.store.snapshot_by_id(identifier,ctx) if identifier else None
        if saved:self.records[name]=(saved,ctx);setattr(self,name,saved['payload'])

    def stock_observed_to(self):
        operation='wb_post_api_analytics_stocks_report_wb_warehouses' if self.market=='wb' else 'ozon_stocks_info'
        stamps=[r['observed_at'] for r in self.stock.get('raw',[]) if r.get('operation')==operation and r.get('observed_at')]
        return max(stamps,key=parse_timestamp) if stamps else self.stock.get('observed_to')

    def ref(self,name,basis,role='measurement',*,start=None,end=None):
        saved,ctx=self.records[name];performance=name.startswith('ad') and self.market=='ozon'
        if name=='funnel':
            operations=['wb_analytics_funnel'] if self.market=='wb' else ['ozon_analytics_data']
            if basis=='cohort_order_date' and self.market=='ozon':operations+=['ozon_fbo_list','ozon_fbs_list','ozon_finance_accrual_by_day']
        elif name.startswith('ad'):operations=['ozonperf_get_api_client_statistics_expense'] if performance else ['wb_get_adv_fullstats','wb_post_adv_stats']
        elif name=='stock':operations=['wb_post_api_analytics_stocks_report_wb_warehouses' if self.market=='wb' else 'ozon_stocks_info']
        else:operations=[self.finance['source']['operation_id']]
        observed=self.rnp.get('source_retrieved_at') if name=='funnel' else self.stock_observed_to() if name=='stock' else saved['payload'].get('retrieved_at')
        return SourceRef(source='ozon_performance_api' if performance else 'wb_seller_api' if self.market=='wb' else 'ozon_seller_api',
            market=self.market,cabinet=self.cabinet,record_type='snapshot',record_id=saved['id'],dataset=ctx['dataset'],
            date_from=str(start or self.start),date_to=str(end or self.end),date_basis=basis,
            retrieved_at=observed or saved['retrieved_at'],stored_at=saved['retrieved_at'],role=role,
            native_methods=native_paths(self.market,operations,performance))

    def current_history(self):
        return next((p for p in self.rnp.get('history',[]) if p['date_from']==str(self.start) and p['date_to']==str(self.end)),{})

    def finance_complete(self):
        s=self.finance.get('summary',{})
        try:
            total=Decimal(s['signed_operations_total']);final=Decimal(s['final_marketplace_total'])
            parts=sum((Decimal(v) for v in s['by_category'].values()),Decimal(0))
            scoped=sum((Decimal(v['signed_amount']) for v in s['by_sku'].values()),Decimal(0))+Decimal(s['unallocated']['signed_amount'])
            matched=all(v.is_finite() for v in (total,final,parts,scoped)) and total==final==parts==scoped
        except (ValueError,KeyError,TypeError,ArithmeticError):return False
        return matched and 'finance_raw' in self.records and self.finance.get('source',{}).get('pagination_complete') is True and s.get('independent_reconciliation')=='matched' and s.get('breakdown_complete') is True and s.get('provisional') is not True
