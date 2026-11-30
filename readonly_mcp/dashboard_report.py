"""A single foreground command coordinating existing native business modules."""
import asyncio
from datetime import date,datetime,timedelta,timezone
from time import time
from uuid import uuid4
from typing import Literal,Any
from readonly_mcp.business_store import BusinessStore,encoded
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.pulse_report import business_rnp
from readonly_mcp.inventory_report import business_inventory
from readonly_mcp.dashboard_contract import MetricFilters
from readonly_mcp.dashboard_adapter import assemble_dashboard
from readonly_mcp.dashboard_view import render_dashboard
from readonly_mcp import collection,dashboard_state as state
from readonly_mcp.dashboard_alerts import AlertThresholds
from readonly_mcp.dashboard_alert_settings import save_thresholds


async def business_dashboard(date_from:date,date_to:date,action:Literal['refresh','assemble','saved','export']='refresh',
    markets:list[Literal['wb','ozon']]|None=None,compare_previous:bool=True,history_periods:int=4,
    filters:MetricFilters|None=None,export_format:Literal['html','json']='html',include_details:bool=False,
    alert_thresholds:AlertThresholds|None=None)->dict[str,Any]:
    """Одна команда: собрать/открыть бизнес-дашборд собственных WB/Ozon без сторонних данных.

    refresh обновляет РНП, финансы, рекламу и текущие остатки; сравнение — предыдущий
    период той же длины. При in_progress продолжай тот же запрос в текущей работе
    после retry_after: готовые компоненты не повторяются. Между запросами нет фоновой
    работы. assemble пересчитывает локальные источники без API. saved/export читают
    готовую версию без API. Возвращает встроенную панель и автономный dashboard_path.
    Недостающие затраты и настройки не угадываются. Сохранённые времена источников
    видны отдельно от времени сборки. Фильтры не прячут общие расходы. Период 1–31
    завершённый день, активный кабинет каждой площадки; кабинеты не переключаются.
    alert_thresholds сохраняет явно выбранные пороги проблем отдельно для каждого
    выбранного кабинета, только при assemble/refresh. Пропущенные поля сохраняют
    прежнее значение. saved/export не меняют настройки и возвращают прежний снимок.
    """
    if not 1<=(date_to-date_from).days+1<=31 or date_to>=datetime.now(timezone(timedelta(hours=3))).date():raise ValueError('Use 1–31 completed days')
    if action not in ('refresh','assemble','saved','export') or not 4<=history_periods<=12 or export_format not in ('html','json'):raise ValueError('Invalid dashboard options')
    if alert_thresholds is not None and action in ('saved','export'):raise ValueError('Threshold changes require assemble or refresh')
    selected=markets if markets is not None else ['wb','ozon']
    if not selected or len(set(selected))!=len(selected) or set(selected)-{'wb','ozon'}:raise ValueError('Select unique WB/Ozon markets')
    cabinets={};connection_errors={}
    for market in ('wb','ozon'):
        if market not in selected:continue
        try:cabinets[market]=active_cabinet(market)
        except ValueError:connection_errors[market]='Кабинет не подключён'
    if not cabinets:return dict(status='needs_setup',connection_errors=connection_errors)
    filters=filters or MetricFilters();store=BusinessStore()
    options=dict(compare_previous=compare_previous,history_periods=history_periods)
    report_context=state.context(cabinets,date_from,date_to,view_options={**options,'filters':filters.model_dump()})
    run_context=state.context(cabinets,date_from,date_to,dataset='business_dashboard_run_v1')
    def guard():
        if any(active_cabinet(m)!=c for m,c in cabinets.items()):raise collection.CollectionScopeChanged()
    def visible(report,identifier,**extra):
        view=report['view'];view['status']=extra.get('status',report['status'])
        return {**dict(status=report['status'],snapshot_id=identifier,source_policy='native_mcp_and_confirmed_local_only',
            view=view,components=report['components'],connection_errors=connection_errors,
            dashboard_path=report.get('dashboard_path'),**({'data':report['data']} if include_details else {})),**extra}
    if action in ('saved','export'):
        saved=store.latest_snapshot(report_context)
        if not saved:return dict(status='not_saved',message='Сначала refresh или assemble')
        guard();report=saved['payload'];result=visible(report,saved['id'])
        if action=='export':result.update(path=state.export_file(store,encoded(report) if export_format=='json' else render_dashboard(report),export_format),format=export_format)
        return result
    owner=state.acquire(store,cabinets)
    if owner is None:return dict(status='in_progress',retry_after=10,reason='dashboard_already_running')
    run={};run_id=None
    try:
        guard()
        if alert_thresholds is not None:
            for market,cabinet in cabinets.items():save_thresholds(store,market,cabinet,alert_thresholds)
        guard();saved=store.latest_snapshot(run_context)
        if action=='refresh' and saved and saved['payload'].get('active') and saved['payload'].get('options')==options and time()-saved['payload']['started_at']<collection.RUN_LIFETIME:run=saved['payload']
        else:run=dict(id=uuid4().hex,active=True,started_at=time(),options=options,components={})
        run_id=run['id']
        def checkpoint():guard();store.save_snapshot(run_context,run,complete=True)
        checkpoint()
        previous_end=date_from-timedelta(days=1);previous_start=previous_end-(date_to-date_from)
        async def work():
            for market,cabinet in cabinets.items():
                jobs=[('current','rnp',date_from,date_to),('current','inventory',date_from,date_to)]
                if compare_previous:jobs.append(('previous','rnp',previous_start,previous_end))
                for period,kind,start,end in jobs:
                    key=f'{market}:{period}:{kind}'
                    if run['components'].get(key,{}).get('status') in ('saved','saved_partial'):continue
                    attempts=run.setdefault('attempts',{})
                    if key not in attempts:attempts[key]=state.begin_attempt(store,market,cabinet,start,end,kind)
                    if action=='refresh':
                        recovered=state.recovered_component(store,market,cabinet,start,end,kind,attempts[key],history_periods)
                        if recovered:
                            run['components'][key]=state.summarize_component(store,recovered,market,cabinet,start,end,kind);checkpoint();continue
                    run['phase']=key;checkpoint()
                    try:
                        if kind=='rnp':result=await business_rnp('refresh' if action=='refresh' else 'assemble',market,start,end,history_periods=history_periods,include_details=True,limit=1000)
                        else:result=await business_inventory('refresh' if action=='refresh' else 'assemble',market,start,end,include_details=True,limit=1000)
                    except (ValueError,KeyError,TypeError):result={'status':'source_unavailable'}
                    guard()
                    if result.get('status')=='in_progress':return result
                    run['components'][key]=state.summarize_component(store,result,market,cabinet,start,end,kind);checkpoint()
            return {'status':'complete'}
        try:outcome=await asyncio.wait_for(work(),timeout=collection.CALL_BUDGET)
        except (asyncio.TimeoutError,collection.CollectionPaused):outcome={'status':'in_progress','retry_after':1}
        if outcome['status']=='in_progress':
            checkpoint();prior=store.latest_snapshot(report_context)
            extra=dict(status='in_progress',run_id=run_id,retry_after=outcome.get('retry_after',1),progress=dict(phase=run.get('phase'),completed_components=len(run['components'])))
            if prior:return visible(prior['payload'],prior['id'],**extra)
            return extra
        guard();report=assemble_dashboard(store,cabinets,date_from,date_to,run['components'],filters,compare_previous)
        retry_components=any(c.get('status') not in ('saved','saved_partial') for c in run['components'].values())
        if retry_components or connection_errors:report['status']='saved_partial'
        report['dashboard_path']=state.export_file(store,render_dashboard(report),'html')
        identifier=store.save_snapshot(report_context,report,complete=True)
        run['active']=retry_components;checkpoint()
        return visible(report,identifier,run_id=run_id)
    except collection.CollectionScopeChanged:return dict(status='unavailable',reason='cabinet_changed')
    finally:state.release(store,owner)
