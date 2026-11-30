"""Full seller pulse assembled from independent, explicitly dated components."""
import asyncio,os,tempfile
from datetime import date,datetime,timedelta,timezone
from typing import Literal,Annotated
from pydantic import Field
from readonly_mcp.business_store import BusinessStore,encoded
from readonly_mcp import collection
from readonly_mcp.advertising_finance import load_bridge,display_bridge
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.profit_inputs import profit_context
from readonly_mcp.profit_report import business_profit
from readonly_mcp.advertising_report import business_advertising
from readonly_mcp.pulse_sources import collect_pulse
from readonly_mcp.pulse_analysis import compose_pulse


async def _business_rnp(action:Literal['refresh','assemble','saved','export'],market:Literal['wb','ozon'],
    date_from:date,date_to:date,history_periods:Annotated[int,Field(ge=4,le=12)]=10,
    maturity_days:Annotated[int,Field(ge=7,le=120)]=28,refresh_components:bool=True,
    limit:Annotated[int,Field(ge=1,le=1000)]=100,query:str|None=None,include_details:bool=False)->dict:
    """Полный РНП своего кабинета: воронка, когорты, реклама, прибыль, прогноз и его ошибка.

    refresh читает источники по запросу; refresh_components=true также обновляет
    прибыль/финансы и рекламу. Долгий сбор WB/Ozon может вернуть in_progress: повтори refresh после
    retry_after; UUID рекламы и завершённые части сохраняются, фоновый опрос не нужен.
    assemble пересчитывает сохранённую воронку и локальную прибыль, читает сохранённую
    рекламу БЕЗ СЕТИ. saved/export читают готовую копию без пересчёта и сети.
    WB — воронка по дате заказа; финансовые продажи по rrDate. Ozon — аналитика
    по её датам; когорты FBO.created_at/FBS.in_process_at, точное сопоставление
    posting_number+SKU с начислениями и проверка количеств с аналитикой.
    Недоступные метрики и несопоставленные когорты — null. Органика не выводится
    вычитанием пересекающихся атрибуций рекламы. Прибыль требует данных этапа 3.
    Прогноз наблюдаемых заказов — среднее 4 полных периодов; его holdout — текущий
    период, обучение только на предыдущих четырёх. WAPE/MAE и наивная модель показаны.
    Выкуп прогнозируется только по когортам старше maturity_days, с >=98% решённых
    заказов и >=20 решённых единиц. Ретроспективная проверка использует актуальную
    версию истории; это не строгая симуляция информации на прошлую дату.
    Один refresh ограничен 120 секундами; контрольные точки чтений и пауз сохраняются.
    Повтор с теми же параметрами продолжает сбор; фоновой работы между вызовами нет.
    financial_bridge: финансовый реестр, реклама, даты, общие расходы и остатки.
    Используется точная финансовая версия расчёта прибыли; assemble пересобирает
    расшифровку без сети. comparison_only — не прибыль и не банковская выплата.
    history_periods — число прошлых периодов той же длины. Доступ истории ограничен API.
    query/limit ограничивают только отображение, summary и экспорт — весь кабинет.
    include_details показывает историю; сохранение и JSON-экспорт только локальные.
    """
    if action not in ('refresh','assemble','saved','export') or not 4<=history_periods<=12 or not 7<=maturity_days<=120 or not 1<=limit<=1000:
        raise ValueError('Invalid RNP options')
    cabinet=active_cabinet(market);context=profit_context(market,cabinet,date_from,date_to,'full_rnp_v1');context['date_basis']='see_components';store=BusinessStore()
    def ctx(dataset):
        if dataset=='profit_product_mapping_v1':return profit_context(market,cabinet,date_from,date_to,dataset)
        return {**context,'dataset':dataset}
    def guard():
        if active_cabinet(market)!=cabinet:raise ValueError('Active cabinet changed during full RNP')
    now=datetime.now(timezone(timedelta(hours=3)))
    if action in ('refresh','assemble'):
        if date_to>=now.date():raise ValueError('Use completed days only')
        if market=='wb' and (date_to-date_from).days+1>365//(history_periods+2):raise ValueError('Requested WB-style comparison history exceeds bounded 365-day window; reduce history_periods')
        options=dict(history_periods=history_periods,maturity_days=maturity_days,refresh_components=refresh_components)
        stage='funnel'
        try:
            run_snapshot=store.latest_snapshot(ctx('full_rnp_refresh_v1'));run=run_snapshot['payload'] if run_snapshot else {}
            resume=action=='refresh' and run.get('active') and run.get('options')==options and now-datetime.fromisoformat(run['created_at'])<timedelta(hours=4)
            if action=='refresh':
                if not resume:run=dict(active=True,options=options,created_at=now.isoformat(),phase='funnel',cached_reads=[])
                def checkpoint(raw=None):
                    guard()
                    if raw is not None:run['cached_reads']=raw
                    store.save_snapshot(ctx('full_rnp_refresh_v1'),run,complete=True)
                if run['phase']=='funnel':
                    collection.set_phase('funnel')
                    source=await collect_pulse(market,date_from,date_to,history_periods,cached_reads=run['cached_reads'],checkpoint=checkpoint)
                    guard();raw=store.save_snapshot(ctx('rnp_funnel_raw_v1'),dict(raw=source.get('raw'),cohort_raw=source.get('cohort_raw')),complete=True)
                    source={k:v for k,v in source.items() if k not in ('raw','cohort_raw')}
                    source.update(raw_snapshot_id=raw,history_periods=history_periods,retrieved_at=datetime.now(timezone.utc).isoformat())
                    run['source_id']=store.save_snapshot(ctx('rnp_funnel_history_v1'),source,complete=True)
                    run.update(phase='components',cached_reads=[]);checkpoint()
                else:
                    saved=store.snapshot_by_id(run['source_id'],ctx('rnp_funnel_history_v1'))
                    if saved is None:raise ValueError('Referenced RNP history is unavailable')
                    source=saved['payload']
                stage='components'
                collection.set_phase('finance')
                if 'profit' not in run:
                    result=await business_profit('refresh' if refresh_components else 'calculate',market,date_from,date_to,include_details=True)
                    if result.get('status')=='in_progress':
                        checkpoint();return dict(status='in_progress',context=context,retry_after=result.get('retry_after',10),completed=['funnel'],component='finance')
                    if result.get('status') in ('unavailable','source_unavailable'):
                        checkpoint();return dict(status='unavailable',context=context,error_stage='finance',message='Финансы не готовы; завершённая воронка сохранена для повтора.')
                    run['profit']=result;checkpoint()
                profit=run['profit']
                collection.set_phase('advertising')
                if 'ads' not in run:
                    ads=await business_advertising('refresh' if refresh_components else 'saved',market,date_from,date_to,include_details=False)
                    if ads.get('status') in ('unavailable','source_unavailable'):
                        checkpoint();return dict(status='unavailable',context=context,error_stage='advertising',message='Реклама недоступна; завершённые этапы сохранены для повтора.')
                    if ads.get('status')=='in_progress':
                        preview=None
                        if 'summary' in ads:
                            preview=compose_pulse(context,source,ads,profit,now.date(),maturity_days=maturity_days)
                            preview.update(status='in_progress',history=source['periods'],options=options,
                                retrieved_at=datetime.now(timezone.utc).isoformat(),source_retrieved_at=source.get('retrieved_at'),raw_snapshot_id=source.get('raw_snapshot_id'))
                            prior=store.latest_snapshot(context)
                            preview_id=store.save_snapshot(context,preview,complete=not (prior and prior['payload']['status'] in ('saved','saved_partial')))
                            preview=display_report(preview,preview_id,limit,query,include_details)
                        checkpoint();return dict(status='in_progress',preview=preview,context=context,retry_after=ads.get('retry_after',10),
                            completed=['funnel','profit_request'],advertising=ads,message='Реклама готовится; повтор продолжит эту выгрузку, без нового сбора завершённых частей.')
                    run['ads']=ads;checkpoint()
                ads=run['ads']
            else:
                saved=store.latest_snapshot(ctx('rnp_funnel_history_v1'))
                if saved is None:return dict(status='not_saved',context=context)
                source=saved['payload']
                if source.get('history_periods')!=history_periods:raise ValueError('Saved history depth differs from requested options')
                profit=await business_profit('calculate',market,date_from,date_to,include_details=True)
                ads=await business_advertising('saved',market,date_from,date_to,include_details=False)
            guard();stage='assembly'
            mapping=store.latest_snapshot(ctx('profit_product_mapping_v1')) if market=='ozon' else None
            if mapping:source['product_articles']=mapping['payload']
            report=compose_pulse(context,source,ads,profit,now.date(),maturity_days=maturity_days)
            if market=='ozon':
                from readonly_mcp.ozon_identity_report import update_rnp_identities
                stage='product_identity';collection.set_phase(stage)
                identity_result=await update_rnp_identities(report,store,cabinet,refresh=action=='refresh')
                if identity_result['status']=='in_progress':
                    checkpoint();return dict(status='in_progress',context=context,component=stage,
                        retry_after=identity_result.get('retry_after',1))
                if action=='refresh' and set(identity_result.get('strict_cost_skus',[]))-set(profit.get('cost_identity_strict_skus',[])):
                    run['identity_profit_recalculation_pending']=True;checkpoint()
                if action=='refresh' and run.get('identity_profit_recalculation_pending'):
                    # Discovery can invalidate a generic article cost applied before identity was known.
                    profit=await business_profit('calculate',market,date_from,date_to,include_details=True)
                    if profit.get('status') in ('source_unavailable','unavailable'):
                        checkpoint();return dict(status='unavailable',context=context,error_stage='identity_profit_recalculation')
                    run['profit']=profit;run['identity_profit_recalculation_pending']=False;checkpoint()
                    identity_quality=report['quality']['product_identity']
                    report=compose_pulse(context,source,ads,profit,now.date(),maturity_days=maturity_days)
                    await update_rnp_identities(report,store,cabinet)
                    report['quality']['product_identity']=identity_quality
            report['financial_bridge']=load_bridge(store,ads,profit.get('financial_snapshot_id'))
            quality=report['quality']
            quality['advertising_financial_bridge_status']=report['financial_bridge']['status']
            quality['advertising_financial_difference_rub']=report['financial_bridge'].get('summary',{}).get('financial_minus_statistics_rub')
            complete=(market!='ozon' or (not quality['product_identity']['unresolved_skus'] and quality['product_identity']['status']!='source_unavailable')) and quality['funnel_status']=='available' and quality['advertising_reconciled'] and quality['profit_status']=='calculated' and quality['cohorts_complete_for_ordered_products'] and quality['order_forecast_validated'] and report['financial_bridge']['status'] in ('matched','difference_present')
            report.update(collection=collection.metadata(),status='saved' if complete else 'saved_partial',options=options,history=source['periods'],
                source_retrieved_at=source.get('retrieved_at'),raw_snapshot_id=source.get('raw_snapshot_id'),
                component_snapshot_ids=dict(advertising=ads.get('snapshot_id'),profit=profit.get('snapshot_id')),
                component_retrieved_at=dict(advertising=ads.get('retrieved_at'),profit=profit.get('retrieved_at')),
                retrieved_at=datetime.now(timezone.utc).isoformat())
            previous=store.latest_snapshot(context)
            preserve=bool(previous and previous['payload']['status']=='saved' and not complete)
            report['previous_complete_snapshot_preserved']=preserve
            identifier=store.save_snapshot(context,report,complete=not preserve)
            if action=='refresh':run['active']=False;checkpoint()
        except (ValueError,KeyError,TypeError,AttributeError,asyncio.TimeoutError) as error:
            return dict(status='unavailable',context=context,error_stage=stage,error_type=type(error).__name__,
                message='Источник или сопоставление не прошли проверку. Последний сохранённый отчёт и завершённые запросы не заменены.')
    else:
        snapshot=store.latest_snapshot(context)
        if snapshot is None:return dict(status='not_saved',context=context)
        report=snapshot['payload'];identifier=snapshot['id']
    if action=='export':
        directory=store.path.parent/'exports';directory.mkdir(parents=True,exist_ok=True)
        fd,path=tempfile.mkstemp(prefix=f'rnp-{market}-{date_from}-{date_to}-',suffix='.json',dir=directory)
        with os.fdopen(fd,'w',encoding='utf-8') as handle:handle.write(encoded(report))
        return dict(status='exported',context=context,snapshot_id=identifier,path=path,format='json')
    return display_report(report,identifier,limit,query,include_details)


def display_report(report,identifier,limit,query,include_details):
    term=(query or '').strip().casefold();rows=report['products']
    selected=[r for r in rows if not term or any(term in str(r.get(k,'')).casefold() for k in ('sku','article','name'))]
    hidden=() if include_details else ('history',)
    visible={k:v for k,v in report.items() if k not in hidden}
    if 'financial_bridge' in visible:visible['financial_bridge']=display_bridge(visible['financial_bridge'],include_details)
    return {**visible,'products':selected[:limit],
        'snapshot_id':identifier,'display_truncated':len(selected)>limit,'matched_products':len(selected),
        'summary_scope':'all products in active cabinet before query/limit'}


async def business_rnp(action:Literal['refresh','assemble','saved','export'],market:Literal['wb','ozon'],
    date_from:date,date_to:date,history_periods:Annotated[int,Field(ge=4,le=12)]=10,
    maturity_days:Annotated[int,Field(ge=7,le=120)]=28,refresh_components:bool=True,
    limit:Annotated[int,Field(ge=1,le=1000)]=100,query:str|None=None,include_details:bool=False)->dict:
    async def work():
        return await _business_rnp(action,market,date_from,date_to,history_periods,maturity_days,
            refresh_components,limit,query,include_details)
    if action!='refresh':return await work()
    cabinet=active_cabinet(market)
    context=profit_context(market,cabinet,date_from,date_to,'full_rnp_v1');context['date_basis']='see_components'
    def guard():
        if active_cabinet(market)!=cabinet:raise collection.CollectionScopeChanged('Cabinet changed during collection')
    return await collection.run_collection(context,dict(history_periods=history_periods,
        maturity_days=maturity_days,refresh_components=refresh_components),work,guard)

business_rnp.__doc__=_business_rnp.__doc__
