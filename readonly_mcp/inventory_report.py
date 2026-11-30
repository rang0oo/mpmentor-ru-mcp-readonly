"""On-demand stock health, ABC and explicit replenishment planning."""
import copy,os,tempfile
from datetime import date,datetime,timezone,timedelta
from typing import Literal
from readonly_mcp import collection
from readonly_mcp.business_store import BusinessStore,encoded
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.profit_inputs import profit_context
from readonly_mcp.inventory_analysis import inventory_report
from readonly_mcp.inventory_sources import collect_inventory
from readonly_mcp.inventory_settings import PlanningInput,load_planning,save_planning,settings_context


def report_context(market,cabinet,start,end):
    return dict(market=market,cabinet=cabinet,dataset='business_inventory_v1',date_from=str(start),date_to=str(end),date_basis='current_stock_and_dated_demand',currency='RUB')


async def business_inventory(action:Literal['refresh','assemble','saved','export','settings','save_settings'],market:Literal['wb','ozon'],
    date_from:date,date_to:date,planning:list[PlanningInput]|None=None,limit:int=100,include_details:bool=False,
    export_format:Literal['json','html']='json')->dict:
    """Остатки, ABC и план поставок своего кабинета WB/Ozon. Только по запросу.

    refresh получает текущие запасы, использует сохранённый полный РНП периода.
    assemble/saved/export не вызывают API. Нужен предварительно сохранённый
    business_rnp. Запасы текущие, даты отчёта относятся к спросу и выручке.
    FBW/FBO и FBS не складываются; нет автоматического объединения уценки.
    ABC по полной финансовой выручке, по прибыли — только если она известна.
    Средние заказы по календарю не считаются спросом без дней отсутствия.
    Для плана спрос, lead_days, review_days, safety_days, pack_size и полный
    список incoming с датами спрашиваются в чате. settings читает; save_settings
    сохраняет ТОЛЬКО явно подтверждённые пользователем значения. Параметры по
    точному SKU и активному кабинету, применяются к основному FBW/FBO запасу.
    Не вычитай недатированные товары в пути и возвраты. incoming_complete=true
    означает подтверждённую полноту списка, включая явно пустой список.
    Рекомендации — расчёт, не создание поставки. Никаких изменений WB/Ozon.
    """
    if market not in ('wb','ozon') or not 1<=limit<=1000 or not 0<=(date_to-date_from).days<365:raise ValueError('Invalid inventory options')
    if action not in ('refresh','assemble','saved','export','settings','save_settings'):raise ValueError('Invalid inventory action')
    if export_format not in ('json','html'):raise ValueError('Invalid export format')
    cabinet=active_cabinet(market);store=BusinessStore();context=report_context(market,cabinet,date_from,date_to)
    def guard():
        if active_cabinet(market)!=cabinet:raise collection.CollectionScopeChanged()
    if action=='save_settings':
        guard();return save_planning(store,market,cabinet,planning)
    if planning is not None:raise ValueError('Planning values are accepted only by save_settings')
    if action=='settings':return dict(status='saved',settings=load_planning(store,market,cabinet),market=market,cabinet=cabinet)
    async def work():
        if action in ('refresh','assemble'):
            if date_to>=datetime.now(timezone(timedelta(hours=3))).date():raise ValueError('Use completed demand days')
            rnp_context={**context,'dataset':'full_rnp_v1','date_basis':'see_components'}
            snapshot=store.latest_snapshot(rnp_context)
            if not snapshot or snapshot['payload'].get('status') not in ('saved','saved_partial'):
                return dict(status='needs_source',context=context,message='Сначала сохраните полный business_rnp за этот период.')
            rnp=copy.deepcopy(snapshot['payload']);rnp['snapshot_id']=snapshot['id']
            source_context={**context,'dataset':'inventory_sources_v1'}
            if action=='refresh':
                try:source=await collect_inventory(market)
                except (ValueError,KeyError,TypeError):
                    return dict(status='source_unavailable',context=context,message='Источник остатков недоступен или схема не прошла проверку. Предыдущий отчёт сохранён.')
                guard()
                source_id=store.save_snapshot(source_context,source,complete=True)
            else:
                saved=store.latest_snapshot(source_context)
                if not saved:return dict(status='not_saved',context=context)
                source=saved['payload'];source_id=saved['id']
            if market=='ozon':
                from readonly_mcp.ozon_identity import IdentityRegistry
                registry=IdentityRegistry(store,cabinet);records=registry.load()
                stock_skus={row['sku'] for row in source['rows']}
                if action=='refresh':
                    from readonly_mcp.ozon_identity_report import ozon_product_identity
                    pending=sorted(s for s in stock_skus if records.get(s,{}).get('status')!='confirmed')
                    for offset in range(0,len(pending),1000):
                        result=await ozon_product_identity('refresh',pending[offset:offset+1000])
                        if result['status']=='in_progress':return result
                        if result['status']!='saved':break
                    records=registry.load()
                existing={r['sku'] for r in rnp['products']}
                rnp['products'].extend(dict(sku=sku) for sku in stock_skus-existing)
                for row in rnp['products']:
                    if row['sku'] in records:row['identity']=records[row['sku']]
            # Exact finance snapshot used by this RNP; no unrelated latest ledger.
            profit_id=rnp.get('component_snapshot_ids',{}).get('profit')
            pctx=profit_context(market,cabinet,date_from,date_to,'business_profit_v1')
            profit=store.snapshot_by_id(profit_id,pctx) if profit_id else None
            finance=store.snapshot_by_id(profit['payload'].get('financial_snapshot_id'),{**pctx,'dataset':'financial_expenses_v1'}) if profit else None
            summary=finance['payload'].get('summary',{}) if finance else {}
            from decimal import Decimal
            rnp['inventory_financial_coverage_complete']=summary.get('independent_reconciliation')=='matched' and summary.get('breakdown_complete') is True and Decimal(str(summary.get('unallocated',{}).get('by_category',{}).get('sales','0')))==0
            strict={r['sku'] for r in rnp['products'] if r.get('identity',{}).get('kind')=='discounted' or r.get('identity',{}).get('status')=='conflict'}
            rnp['inventory_profit_identity_valid']=not strict-set(profit['payload'].get('cost_identity_strict_skus',[])) if profit else not strict
            planning_snapshot=store.latest_snapshot(settings_context(market,cabinet))
            values=planning_snapshot['payload']['settings'] if planning_snapshot else {}
            report=inventory_report(market,cabinet,date_from,date_to,rnp,source,values)
            report['planning_snapshot_id']=planning_snapshot['id'] if planning_snapshot else None
            report.update(context=context,source_snapshot_id=source_id,financial_snapshot_id=finance['id'] if finance else None,
                retrieved_at=datetime.now(timezone.utc).isoformat(),analytics_by_sku=source.get('analytics_by_sku',{}))
            guard();identifier=store.save_snapshot(context,report,complete=True)
        else:
            saved=store.latest_snapshot(context)
            if not saved:return dict(status='not_saved',context=context)
            report=saved['payload'];identifier=saved['id']
        if action=='export':
            folder=store.path.parent/'exports';folder.mkdir(parents=True,exist_ok=True)
            fd,path=tempfile.mkstemp(prefix=f'inventory-{market}-',suffix='.'+export_format,dir=folder)
            content=encoded(report)
            if export_format=='html':
                from readonly_mcp.inventory_dashboard import render_dashboard
                content=render_dashboard(report)
            with os.fdopen(fd,'w',encoding='utf-8') as handle:handle.write(content)
            return dict(status='exported',path=path,format=export_format,snapshot_id=identifier)
        visible={k:v for k,v in report.items() if include_details or k!='analytics_by_sku'}
        return {**visible,'products':report['products'][:limit],'snapshot_id':identifier,
            'display_truncated':len(report['products'])>limit,'total_products':len(report['products'])}
    if action!='refresh':return await work()
    return await collection.run_collection(context,{},work,guard,store=store)
