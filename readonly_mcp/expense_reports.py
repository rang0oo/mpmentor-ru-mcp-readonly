"""On-demand financial source snapshots, normalized expense ledger and local export."""
import asyncio
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.business_store import BusinessStore, encoded
from readonly_mcp import collection
from readonly_mcp.expense_ledger import normalize_wb, normalize_ozon, summarize_ledger
from readonly_mcp.expense_sources import collect_expenses
from readonly_mcp.financial_controls import reconcile_wb, reconcile_ozon


async def _business_expenses(action:Literal['refresh','saved','export'],market:Literal['wb','ozon'],
                            date_from:date,date_to:date,include_operations:bool=False)->dict:
    """Реестр финансовых расходов WB/Ozon с сохранением источника и знаков.

    refresh — прочитать и сохранить период 1..31 завершённых дней. Долгий сбор
    возвращает in_progress/retry_after; тот же refresh продолжает сохранённые чтения
    и паузы. Работа только внутри вызова, бюджет 120 секунд. saved/export
    работают только с локальной копией. Сначала проверь активный кабинет.
    Ответ включает категории, суммы SKU и нераспределённые расходы; операции
    выдаются при include_operations=true, экспорт всегда содержит их полностью.
    Положительное signed_amount — начисление продавцу, отрицательное — удержание.
    summary не складывается с операциями. Операции не складываются с источником.
    pagination_complete означает только исчерпание страниц. Для полноты экономики
    проверяй summary.breakdown_complete, provisional и independent_reconciliation.
    WB: effective commission = signed(forPay)-signed(retailAmount)+signed(acquiringFee).
    Это комиссия с эффектом скидок/НДС в базе retailAmount; ppvzSalesCommission —
    справочно, повторно не вычитать. Сверяются статьи и bankPaymentSum каждого отчёта.
    Ozon: используется эффективная commission, sale_commission — номинальная.
    Контроль — изменение баланса минус банковские переводы. Если контроль расширяет
    неделю, дополнительные дни загружаются только для сверки, период ответа неизменен.
    final_marketplace_total доступен только при полной раскладке и успешной сверке;
    profit всегда null. Рекламу fullstats/Performance повторно не прибавлять.
    Неполная загрузка не заменяет последнюю полную. Пишет локальную БД/JSON,
    не изменяет кабинеты, не запускает расписание. Финансовые копии могут содержать
    коммерческие данные. Экспорт предназначен пользователю, не для публикации.
    """
    if action not in ('refresh','saved','export') or market not in ('wb','ozon'):
        raise ValueError('Invalid report action/market')
    if date_from>date_to or (date_to-date_from).days>=31:
        raise ValueError('Use an ordered period of 1..31 days')
    if action=='refresh' and date_to>=datetime.now(timezone(timedelta(hours=3))).date():
        raise ValueError('Use completed days only')
    cabinet=active_cabinet(market);store=BusinessStore()
    context=dict(market=market,cabinet=cabinet,dataset='financial_expenses_v1',date_from=str(date_from),
                 date_to=str(date_to),date_basis='rrDate' if market=='wb' else 'accrual_date',currency='RUB')
    if action=='refresh':
        raw_id=None
        stage='source_collection'
        try:
            rows,types,source=await collect_expenses(market,date_from,date_to)
            if active_cabinet(market)!=cabinet: raise ValueError('Active cabinet changed during refresh')
            if not source['pagination_complete']: raise ValueError('Financial pagination incomplete')
            date_field='rrDate' if market=='wb' else 'date'
            if any(not date_from<=date.fromisoformat(row[date_field][:10])<=date_to for row in rows):
                raise ValueError('Financial row outside requested reporting period')
            raw_context={**context,'dataset':'financial_expenses_raw_v1'}
            raw_id=store.save_snapshot(raw_context,dict(rows=rows,type_dictionary=types,source=source),complete=True)
            stage='normalization'
            operations=normalize_wb(rows) if market=='wb' else normalize_ozon(rows,types)
            summary=summarize_ledger(operations)
            control=source.get('control',{})
            reconciliation=dict(status=control.get('status','not_performed'))
            if control.get('status')=='available':
                stage='independent_reconciliation'
                if market=='wb':
                    reconciliation=reconcile_wb(rows,operations,control['reports'],str(date_from),str(date_to))
                else:
                    full_ops=normalize_ozon(rows+control['supplementary_rows'],types)
                    full_summary=summarize_ledger(full_ops)
                    reconciliation=reconcile_ozon(full_summary['signed_operations_total'],control['details'],
                        control['date_from'],control['date_to'])
                    reconciliation['control_breakdown_complete']=full_summary['breakdown_complete']
                    if not full_summary['breakdown_complete'] and reconciliation['status']=='matched':
                        reconciliation['status']='components_incomplete'
                reconciliation['date_from']=control['date_from']
                reconciliation['date_to']=control['date_to']
            summary['independent_reconciliation']=reconciliation['status']
            summary['provisional']=not (summary['breakdown_complete'] and reconciliation['status']=='matched')
            if not summary['provisional']:summary['final_marketplace_total']=summary['signed_operations_total']
            public_source={k:v for k,v in source.items() if k!='control'}
            report=dict(collection=collection.metadata(),context=context,source=public_source,raw_snapshot_id=raw_id,operations=operations,
                        summary=summary,reconciliation=reconciliation,pagination_complete=True,
                        retrieved_at=datetime.now(timezone.utc).isoformat())
            previous=store.latest_snapshot(context)
            preserve_verified=bool(previous and previous['payload']['summary'].get('final_marketplace_total') is not None
                and summary['final_marketplace_total'] is None)
            report['last_reconciled_snapshot_preserved']=preserve_verified
            snapshot=store.save_snapshot(context,report,complete=not preserve_verified)
        except (ValueError,KeyError,TypeError,AttributeError,asyncio.TimeoutError) as error:
            return dict(status='unavailable',context=context,raw_snapshot_id=raw_id,
                error_stage=stage,error_type=type(error).__name__,
                message='Источник недоступен, превышен лимит ожидания или не прошла проверка данных. Последняя полная копия сохранена.')
    else:
        saved=store.latest_snapshot(context)
        if saved is None:return dict(status='not_saved',context=context)
        report=saved['payload'];snapshot=saved['id']
    if action=='export':
        directory=store.path.parent/'exports';directory.mkdir(parents=True,exist_ok=True)
        fd,path=tempfile.mkstemp(prefix=f'expenses-{market}-{date_from}-{date_to}-',suffix='.json',dir=directory)
        with os.fdopen(fd,'w',encoding='utf-8') as handle:handle.write(encoded(report))
        return dict(status='exported',path=path,format='json',context=context,snapshot_id=snapshot)
    return {**{k:v for k,v in report.items() if include_operations or k!='operations'},
            'snapshot_id':snapshot,'status':'saved_reconciled' if report['summary'].get('final_marketplace_total') is not None else 'saved_partial_economics'}


async def business_expenses(action:Literal['refresh','saved','export'],market:Literal['wb','ozon'],
                            date_from:date,date_to:date,include_operations:bool=False)->dict:
    async def work():return await _business_expenses(action,market,date_from,date_to,include_operations)
    if action!='refresh':return await work()
    cabinet=active_cabinet(market)
    context=dict(market=market,cabinet=cabinet,dataset='financial_expenses_v1',date_from=str(date_from),
        date_to=str(date_to),date_basis='rrDate' if market=='wb' else 'accrual_date',currency='RUB')
    def guard():
        if active_cabinet(market)!=cabinet:raise collection.CollectionScopeChanged('Cabinet changed during collection')
    return await collection.run_collection(context,{},work,guard)

business_expenses.__doc__=_business_expenses.__doc__
