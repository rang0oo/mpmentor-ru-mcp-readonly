"""On-demand profit orchestration. Calculation from saved data never makes API calls."""
from readonly_mcp import collection
import asyncio,os,tempfile
from datetime import date,datetime,timedelta,timezone
from typing import Literal
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.business_store import BusinessStore,encoded
from readonly_mcp.expense_reports import business_expenses
from readonly_mcp.profit_inputs import profit_context
from readonly_mcp.profit_analysis import trade_lines,calculate_profit


async def product_articles(rows):
    """Read exact SKU/offer mapping; never match names or silently choose conflicts."""
    from ozon_mcp import server
    identifiers=sorted({str(p['sku']) for r in rows for p in (r.get('posting') or {}).get('products',[]) if p.get('commission') is not None})
    mapping={};spec=server.catalog.get('ozon_product_info_list')
    if spec is None or spec.safety!='read':raise ValueError('Read-only product mapping unavailable')
    for offset in range(0,len(identifiers),1000):
        async def fetch():
            result=await asyncio.wait_for(server.client.call_spec(spec,json_body={'sku':identifiers[offset:offset+1000]}),timeout=45)
            if not result.get('ok'):raise ValueError('Product mapping unavailable')
            return result
        result=await collection.read(['ozon','product_info',identifiers[offset:offset+1000]],fetch)
        for row in result['data']['items']:
            for sku in {str(row['sku'])}|{str(r['sku']) for r in row.get('sources',[])}:
                if sku not in identifiers:continue
                if sku in mapping and mapping[sku]!=row['offer_id']:raise ValueError('Ambiguous SKU/article mapping')
                mapping[sku]=row['offer_id']
    return mapping


async def business_profit(action:Literal['refresh','calculate','saved','export'],market:Literal['wb','ozon'],
                          date_from:date,date_to:date,allocation_method:Literal['at_business','by_revenue','by_units']='at_business',
                          include_details:bool=False)->dict:
    """Прибыль своего кабинета и вклад каждого SKU. Только по запросу.

    refresh загружает финансовый реестр и справочник Ozon. calculate пересчитывает
    уже сохранённый финансовый период с текущими локальными настройками БЕЗ СЕТИ.
    saved/export читают готовую копию, не пересчитывают и не обращаются к API.
    Требуются сверенная экономика, себестоимость на дату продажи, подтверждённая
    восстановленная себестоимость возвратов, полный список внеплощадочных расходов
    и подтверждённые налоговые суммы периода. questions содержит вопросы для чата.
    Режим выбирает каждый пользователь через save_business_settings: чужих настроек
    и стандартных 15% нет. Недостающую себестоимость сохраняй с точным SKU и датой.
    Периодные расходы/налоги/возвраты запоминай через save_profit_inputs.
    forecast — ПРОГНОЗ полной прибыли, маржинальности и налогов: неуказанные внешние
    расходы=0 с предупреждением, возвраты без факта оценены по датированной
    себестоимости единицы. Фактические суммы имеют приоритет. Для УСН без НДС
    налог прогнозируется по выбранной пользователем базе и ставке; для ОСНО/патента
    и НДС требуется явная модель/суммы, отсутствующие параметры не угадываются.
    estimated_profit и estimated_tax — прежний отдельно помеченный управленческий резерв
    для УСН без НДС при неизменных настройках; это не фактический налог к уплате.
    forecast.by_sku всегда распределяет общую нагрузку внутри кабинета по финансовым
    продажам до вычета возвратов; фильтры не меняют доли, allocation сверяет сумму.
    В подтверждённой части общие расходы по умолчанию остаются общими. direct_profit_before_shared — вклад
    товара, не полная прибыль SKU. Явный allocation_method распределяет только общие
    суммы; оценочный характер распределения отражён в allocation. Не добавляй рекламную
    статистику к расходам повторно. Include_details включает строки и применение цен.
    daily содержит финансовые дни, сверку с периодом и недатированный налоговый
    остаток. Себестоимость выбирается по saleDt WB, признаётся по rrDate;
    Ozon — по accrual_date. gross_profit исключает расходы площадки,
    operating_profit требует полной классификации; это не profit_before_tax.
    Локальная запись/экспорт; цены, остатки, рекламу и кабинеты не меняет.
    """
    if action not in ('refresh','calculate','saved','export'):raise ValueError('Invalid profit action')
    cabinet=active_cabinet(market);context=profit_context(market,cabinet,date_from,date_to,'business_profit_v1');store=BusinessStore()
    if action in ('saved','export'):
        snapshot=store.latest_snapshot(context)
        if snapshot is None:return dict(status='not_saved',context=context)
        report=snapshot['payload'];identifier=snapshot['id']
    else:
        if date_to>=datetime.now(timezone(timedelta(hours=3))).date():raise ValueError('Use completed days only')
        input_snapshot=store.latest_snapshot({**context,'dataset':'profit_inputs_v1'})
        inputs=input_snapshot['payload'] if input_snapshot else {}
        if action=='refresh':
            result=await business_expenses('refresh',market,date_from,date_to)
            if result.get('status')=='in_progress':return {**result,'context':context,'component':'financial_expenses'}
            if result.get('status')!='saved_reconciled':return dict(status='source_unavailable',context=context,financial_status=result.get('status'),period_inputs=inputs)
        finance_context={**context,'dataset':'financial_expenses_v1'}
        snapshot=store.latest_snapshot(finance_context)
        if snapshot is None:return dict(status='source_unavailable',context=context,message='Сначала загрузите финансовый период через refresh.',period_inputs=inputs)
        finance=snapshot['payload']
        raw=store.snapshot_by_id(finance['raw_snapshot_id'],{**context,'dataset':'financial_expenses_raw_v1'})
        if raw is None:return dict(status='source_unavailable',context=context,message='Точная исходная версия финансового отчёта недоступна.',period_inputs=inputs)
        mapping_context={**context,'dataset':'profit_product_mapping_v1'}
        mapping_snapshot=store.latest_snapshot(mapping_context);mapping=mapping_snapshot['payload'] if mapping_snapshot else {}
        mapping_status='saved' if mapping_snapshot else 'not_available'
        if market=='ozon' and action=='refresh':
            try:
                mapping=await product_articles(raw['payload']['rows'])
                mapping_status='current_catalog';store.save_snapshot(mapping_context,mapping,complete=True)
            except (ValueError,KeyError,TypeError,asyncio.TimeoutError):
                mapping={};mapping_status='unavailable_use_explicit_sku_costs'
                store.save_snapshot(mapping_context,mapping,complete=True)
        if active_cabinet(market)!=cabinet:raise ValueError('Active cabinet changed during refresh')
        try:
            lines=trade_lines(market,raw['payload']['rows'],mapping)
            report=calculate_profit(finance,lines,store,inputs,allocation_method)
        except (ValueError,KeyError,TypeError) as error:
            return dict(status='source_unavailable',context=context,error_type=type(error).__name__,
                message='Исходная схема, количество или привязка пользовательских данных не прошли проверку. Последняя готовая копия сохранена.')
        report.update(context=context,period_inputs=inputs,financial_snapshot_id=snapshot['id'],raw_snapshot_id=raw['id'],
            profit_inputs_snapshot_id=input_snapshot['id'] if input_snapshot else None,
            product_mapping_status=mapping_status,trade_lines=lines,retrieved_at=datetime.now(timezone.utc).isoformat())
        report['daily']['source_snapshot_ids']=dict(finance=snapshot['id'],raw=raw['id'],period_inputs=input_snapshot['id'] if input_snapshot else None)
        previous=store.latest_snapshot(context)
        preserve=bool(previous and previous['payload']['status']=='calculated' and report['status']!='calculated')
        report['last_calculated_snapshot_preserved']=preserve
        identifier=store.save_snapshot(context,report,complete=not preserve)
    if action=='export':
        directory=store.path.parent/'exports';directory.mkdir(parents=True,exist_ok=True)
        fd,path=tempfile.mkstemp(prefix=f'profit-{market}-{date_from}-{date_to}-',suffix='.json',dir=directory)
        with os.fdopen(fd,'w',encoding='utf-8') as handle:handle.write(encoded(report))
        return dict(status='exported',context=context,path=path,format='json',snapshot_id=identifier)
    hidden=() if include_details else ('trade_lines','cost_applications')
    return {**{k:v for k,v in report.items() if k not in hidden},'snapshot_id':identifier}
