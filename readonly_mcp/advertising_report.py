"""Saved advertising reports, resumable Ozon jobs and explicitly scoped DRR."""
import asyncio
import os
import tempfile
from datetime import date,datetime,timedelta,timezone
from typing import Literal
from uuid import UUID
from readonly_mcp.business_store import BusinessStore,encoded
from readonly_mcp import collection
from readonly_mcp.advertising_finance import load_bridge,display_bridge
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.ozon_advertising import ReportRateLimited
from readonly_mcp.advertising_analysis import reconcile_advertising,align_daily_controls
from readonly_mcp.advertising_jobs import advance_jobs,to_fragment,make_plan,shared_fragments
from readonly_mcp.advertising_sources import collect_wb,start_ozon,seller_bases,performance_cabinet


async def _business_advertising(action:Literal['refresh','saved','export'],market:Literal['wb','ozon'],
    date_from:date,date_to:date,include_details:bool=False,
    resume_report_ids:dict[str,UUID]|None=None)->dict:
    """Реклама и ДРР SKU: запрос, сохранённая копия или JSON-экспорт.

    Период 1..31 завершённых дней МСК. refresh читает API только по запросу.
    Долгий сбор WB/Ozon возвращает in_progress/retry_after до тайм-аута MCP;
    повтор с тем же периодом использует контрольные точки, бюджет вызова 120 секунд.
    Ozon: CPC, выбранные товары (Комбо+CPO как один сверяемый инструмент),
    все товары по продвигаемому SKU из отчёта заказов. Возвращает in_progress;
    повтори refresh после retry_after с тем же периодом, UUID запоминаются локально.
    При неопределённой отправке сначала проверь statistics/externallist; найденные
    UUID можно передать в resume_report_ids={campaign_id: UUID}. Период/вид/кампания
    отчёта всё равно проверяются. Не создавай замену не проверив существующие отчёты.
    Не запускает фонового опроса. saved/export не обращаются к сети.
    WB: дни/платформы/SKU/кампании fullstats, статистика медиа и поисковые кластеры.
    Расход медиа считается один раз; баннеры без исторической разбивки SKU — общие.
    Кластеры — детализация расходов кампании, не дополнительные расходы.
    История списаний WB отдельна от статистики, их разница не является доказанной
    ошибкой учёта. Ozon: контроль по statistics/expense; неподдержанные кампании
    остаются общими расходами. Не добавлять результат к business_expenses.
    ДРР: заказы, продажи до/после возвратов, атрибуция рекламы раздельно.
    WB сохраняет итог кампании, сумму SKU и расхождения уровней кампания/день/платформа.
    saved_with_component_differences: итог кампаний сверён, остаток SKU не распределён.
    Округление — неподтверждённая гипотеза; величина остатка не служит допуском.
    Полный ДРР товара доступен только при полном распределении. drr_direct
    показывает только известные прямые расходы, не полный ДРР товара.
    CTR/CPC/CPO и атрибутированные показатели разделены по scope. Атрибутированные
    продажи могут пересекаться и не являются фактическими выкупами.
    financial_bridge сравнивает рекламу с сохранённым финансовым реестром того же
    кабинета и периода, без дополнительного запроса API. Неизвестный реестр —
    needs_financial_source. Даты статистики, начислений и списаний не смешиваются.
    Смена рекламной базы — comparison_only, исходная прибыль не изменяется.
    Экономика и прибыль не рассчитываются. include_details включает источники
    и детализацию; JSON-экспорт всегда полный и может содержать данные бизнеса.
    """
    if action not in ('refresh','saved','export') or market not in ('wb','ozon'):
        raise ValueError('Invalid advertising action/market')
    if resume_report_ids and (action!='refresh' or market!='ozon'):
        raise ValueError('Report UUID recovery is only available for Ozon refresh')
    if date_from>date_to or (date_to-date_from).days>=31:
        raise ValueError('Use 1..31 days')
    if action=='refresh' and date_to>=datetime.now(timezone(timedelta(hours=3))).date():
        raise ValueError('Use completed days')
    cabinet=active_cabinet(market);store=BusinessStore()
    context=dict(market=market,cabinet=cabinet,dataset='advertising_report_v1',date_from=str(date_from),
        date_to=str(date_to),date_basis='advertising_statistics_MSK',currency='RUB')
    if action!='refresh':
        saved=store.latest_snapshot(context)
        if saved is None:saved=store.latest_snapshot({**context,'dataset':'advertising_partial_v1'})
        if saved is None:return dict(status='not_saved',context=context)
        report=saved['payload'];snapshot=saved['id']
    else:
        perf=performance_cabinet() if market=='ozon' else None
        if market=='ozon' and perf!=cabinet:
            raise ValueError('Seller/Performance cabinet pairing must be verified before joining')
        def guard():
            if active_cabinet(market)!=cabinet or (market=='ozon' and performance_cabinet()!=perf):
                raise ValueError('Cabinet changed while collecting advertising')
        try:
            task=None;cluster_analysis=None
            if market=='wb':
                collected=await collect_wb(date_from,date_to)
                controls=collected['controls'];fragments=collected['fragments']
                control_complete=collected['control_complete'];source=collected['source'];raw=collected['raw']
                cluster_analysis=collected.get('clusters')
            else:
                checkpoint={**context,'dataset':'advertising_jobs_v1'}
                prior=store.latest_snapshot(checkpoint)
                task=prior['payload'] if prior and not prior['payload']['complete'] else await start_ozon(date_from,date_to)
                if task['performance_cabinet']!=perf:raise ValueError('Checkpoint Performance cabinet mismatch')
                indexed={j['campaign_id']:j for j in task['jobs']}
                for job in make_plan(task['controls'],task['inventory']):
                    if job['campaign_id'] not in indexed:
                        task['jobs'].append(job);indexed[job['campaign_id']]=job
                for identifier,value in (resume_report_ids or {}).items():
                    if identifier not in indexed:raise ValueError('UUID recovery campaign is outside current plan')
                    job=indexed[identifier]
                    recovered=str(UUID(str(value)))
                    if job.get('result') is not None:
                        if job.get('report_id')!=recovered:raise ValueError('Cannot replace a completed report in a checkpoint')
                        continue
                    job.update(report_id=recovered,submission_state='submitted')
                def save():
                    guard();store.save_snapshot(checkpoint,task,complete=True)
                save()
                ready=await advance_jobs(task['jobs'],date_from,date_to,save)
                if not ready:
                    fragments=align_daily_controls([to_fragment(j) for j in task['jobs'] if j.get('result') is not None]+shared_fragments(task),task.get('control_days',[]))
                    partial=dict(context=context,source=dict(kind='Ozon controls; detail jobs pending'),bases_status='not_loaded',
                        retrieved_at=datetime.now(timezone.utc).isoformat(),fragments=fragments,is_partial=True,
                        **reconcile_advertising(task['controls'],fragments,{},task['control_complete']))
                    store.save_snapshot({**context,'dataset':'advertising_partial_v1'},partial,complete=True)
                    public={k:v for k,v in partial.items() if include_details or k!='fragments'}
                    return dict(**public,status='in_progress',retry_after=10,
                        jobs_ready=sum(j.get('result') is not None for j in task['jobs']),jobs_total=len(task['jobs']))
                controls=task['controls'];fragments=[to_fragment(j) for j in task['jobs']]+shared_fragments(task)
                control_complete=task['control_complete'];source=dict(kind='Ozon Performance expense controls',performance_cabinet=perf)
                raw=task
            if task is not None:fragments=align_daily_controls(fragments,task.get('control_days',[]))
            guard();bases={};bases_complete=False;bases_status='unavailable'
            try:
                bases,bases_complete,base_cabinet=await seller_bases(market,date_from,date_to)
                if base_cabinet!=cabinet:raise ValueError('Seller base cabinet mismatch')
                bases_status='ok' if bases_complete else 'partial'
            except (ValueError,KeyError,TypeError,asyncio.TimeoutError):
                bases={};bases_complete=False
            guard()
            report=dict(collection=collection.metadata(),context=context,source=source,bases_status=bases_status,
                retrieved_at=datetime.now(timezone.utc).isoformat(),fragments=fragments,
                **reconcile_advertising(controls,fragments,bases,control_complete,bases_complete=bases_complete))
            if cluster_analysis is not None:
                report['cluster_analysis']={k:v for k,v in cluster_analysis.items() if k!='raw'}
            raw_id=store.save_snapshot({**context,'dataset':'advertising_raw_v1'},raw,complete=True)
            report['raw_snapshot_id']=raw_id
            report['financial_bridge']=load_bridge(store,report)
            snapshot=store.save_snapshot(context,report,complete=True)
            if task is not None:
                task['complete']=bases_complete;save()
        except ReportRateLimited as error:
            return dict(status='in_progress',context=context,retry_after=error.retry_after,
                reason='explicit_http_429_rejection',message='Ozon отклонил запрос по лимиту. UUID и готовые части сохранены; повтор разрешён после указанной паузы.')
        except (ValueError,KeyError,TypeError,AttributeError,asyncio.TimeoutError) as error:
            return dict(status='unavailable',context=context,error_type=type(error).__name__,
                message='Источник или проверка рекламного отчёта недоступны. Последняя сохранённая копия не заменена; UUID задания сохранён, если был получен.')
    if action=='export':
        directory=store.path.parent/'exports';directory.mkdir(parents=True,exist_ok=True)
        fd,path=tempfile.mkstemp(prefix=f'ads-{market}-{date_from}-{date_to}-',suffix='.json',dir=directory)
        with os.fdopen(fd,'w',encoding='utf-8') as handle:handle.write(encoded(report))
        return dict(status='exported',path=path,snapshot_id=snapshot,context=context)
    output={k:v for k,v in report.items() if include_details or k!='fragments'}
    if 'financial_bridge' in output:output['financial_bridge']=display_bridge(output['financial_bridge'],include_details)
    if not include_details and 'cluster_analysis' in output:
        output['cluster_analysis']={k:v for k,v in output['cluster_analysis'].items() if k!='rows'}
    reconciled=report['summary'].get('control_reconciliation_complete',False)
    complete=reconciled and report['bases_status']=='ok' and report.get('cluster_analysis',{}).get('status','ok')=='ok'
    return {**output,'snapshot_id':snapshot,'status':('saved' if report['summary']['allocation_complete']
            else 'saved_with_component_differences' if (report['summary'].get('campaigns_with_component_differences',0) or report['summary'].get('source_hierarchy_difference_count',0) or report['summary'].get('reported_component_difference_rub','0') not in ('0','0.00'))
            else 'saved_with_shared_costs') if complete else 'saved_partial'}


async def business_advertising(action:Literal['refresh','saved','export'],market:Literal['wb','ozon'],
    date_from:date,date_to:date,include_details:bool=False,resume_report_ids:dict[str,UUID]|None=None)->dict:
    async def work():return await _business_advertising(action,market,date_from,date_to,include_details,resume_report_ids)
    if action!='refresh':return await work()
    cabinet=active_cabinet(market);perf=performance_cabinet() if market=='ozon' else None
    context=dict(market=market,cabinet=cabinet,dataset='advertising_report_v1',date_from=str(date_from),
        date_to=str(date_to),date_basis='advertising_statistics_MSK',currency='RUB')
    def guard():
        if active_cabinet(market)!=cabinet or (market=='ozon' and performance_cabinet()!=perf):
            raise collection.CollectionScopeChanged('Cabinet changed during collection')
    return await collection.run_collection(context,{},work,guard)

business_advertising.__doc__=_business_advertising.__doc__
