"""On-demand local balance valuation and native-profit sensitivity scenarios."""
import json
from datetime import date,datetime,timezone,timedelta
from typing import Literal,Any
from readonly_mcp.business_store import BusinessStore
from readonly_mcp.business_settings import active_cabinet
from readonly_mcp.valuation_inputs import ValuationBook,book_context
from readonly_mcp.valuation_analysis import analyze_book,profit_scenarios
from readonly_mcp.dashboard_sources import NativeBundle
from readonly_mcp.dashboard_profit import evidence


def verified_history(store,market,cabinet,identifiers):
    history=[]
    for identifier in sorted(set(identifiers)):
        with store.connection() as db:record=db.execute('SELECT context FROM snapshots WHERE id=? AND complete=1',(identifier,)).fetchone()
        if not record:continue
        ctx=json.loads(record['context'])
        if ctx['market']!=market or ctx['cabinet']!=cabinet or ctx['dataset']!='business_profit_v1':continue
        start=date.fromisoformat(ctx['date_from']);end=date.fromisoformat(ctx['date_to'])
        bundle=NativeBundle(store,market,cabinet,start,end,{},'current')
        bundle.load('profit',identifier,ctx)
        if not bundle.profit:continue
        bundle.load('finance',bundle.profit.get('financial_snapshot_id'),{**ctx,'dataset':'financial_expenses_v1'})
        if bundle.finance:bundle.load('finance_raw',bundle.finance.get('raw_snapshot_id'),{**ctx,'dataset':'financial_expenses_raw_v1'})
        if market=='ozon':
            from readonly_mcp.ozon_identity import IdentityRegistry
            bundle.rnp={'products':[dict(sku=k,identity=v) for k,v in IdentityRegistry(store,cabinet).load().items()]}
        try:verified=evidence(bundle)['profit_ok']
        except (ValueError,KeyError,TypeError,ArithmeticError):verified=False
        history.append(dict(snapshot_id=identifier,date_from=str(start),date_to=str(end),profit=bundle.profit.get('summary',{}).get('profit'),verified=verified))
    return history


def valuation_view(store,market,cabinet,as_of):
    ctx=book_context(market,cabinet,as_of);saved=store.latest_snapshot(ctx)
    book=ValuationBook.model_validate(saved['payload']['book']) if saved else ValuationBook()
    result=analyze_book(book,as_of)
    identifiers=[i for scenario in book.scenarios for i in scenario.profit_snapshot_ids]
    result['scenarios']=profit_scenarios(book.scenarios,verified_history(store,market,cabinet,identifiers),as_of)
    result.update(input_snapshot_id=saved['id'] if saved else None,retrieved_at=saved['retrieved_at'] if saved else None,
        market=market,cabinet=cabinet,shared_business_total=None,
        scope_note='Только явно отнесённая к этому кабинету доля. WB и Ozon автоматически не складываются: общий банковский счёт или долг может пересекаться.',
        questions=['Укажите на дату оценки деньги, дебиторку, собственные запасы по состоянию, другие активы и обязательства с уникальными ID и документами; подтвердите полноту категорий и отсутствие пересечений.'] if result['net_assets_rub'] is None else [])
    return result


def cached_view(bundle):
    if not hasattr(bundle,'_valuation'):
        bundle._valuation=valuation_view(bundle.store,bundle.market,bundle.cabinet,bundle.end)
    return bundle._valuation


def stock_cost_candidate(bundle):
    """Available primary stock at exact dated SKU cost; ownership/condition remain unknown."""
    from decimal import Decimal
    from readonly_mcp.marketplace_time import parse_timestamp
    from datetime import timedelta
    observed=bundle.stock_observed_to();primary='fbw' if bundle.market=='wb' else 'fbo'
    result=dict(status='unavailable',as_of=observed,primary_scheme=primary,value_rub=None,known_subtotal_rub=None,products=[],
        formula='sum(available primary units × exact SKU cost effective on observation date)',
        note='Оценка только свободного основного запаса, не подтверждённый актив. Собственность и состояние не подтверждены; FBS, резервы и товары в пути не включены. В балансовую оценку автоматически не добавляется.')
    if not observed or bundle.stock.get('quality',{}).get('primary_source_complete') is not True:return result
    day=parse_timestamp(observed).astimezone(timezone(timedelta(hours=3))).date()
    costs=bundle.store.settings(bundle.market,bundle.cabinet,str(day))['costs'];positions={}
    for row in bundle.stock.get('rows',[]):
        if row['scheme']==primary:positions[row['sku']]=positions.get(row['sku'],0)+row['available']
    if not positions:return result
    total=Decimal(0);missing=[]
    for sku,units in sorted(positions.items()):
        matches=[r for r in costs.values() if r.get('sku')==sku]
        cost=matches[0] if len(matches)==1 else None
        value=Decimal(cost['amount'])*units if cost else None
        if value is None:missing.append(sku)
        else:total+=value
        result['products'].append(dict(sku=sku,units=units,unit_cost=cost['amount'] if cost else None,value_rub=str(value) if value is not None else None,cost_revision_id=cost.get('input_revision_id') if cost else None))
    result.update(status='partial_estimate' if missing else 'estimated',value_rub=None if missing else str(total),known_subtotal_rub=str(total),missing_cost_skus=missing,
        stock_snapshot_id=bundle.records.get('stock',({},))[0].get('id'))
    return result


def business_valuation(action:Literal['settings','save_settings','assemble','saved'],market:Literal['wb','ozon'],as_of:date,
                       book:ValuationBook|None=None,confirmed:bool=False)->dict[str,Any]:
    """Стоимость бизнеса: локальный реестр активов/обязательств и отдельные сценарии.

    Только по запросу, без API. settings читает редакцию точной даты, save_settings
    заменяет весь реестр этой даты только по явному подтверждению показанных данных
    (confirmed=true); старые редакции сохраняются. Каждый новый пользователь вводит
    свои значения; нет ставок, мультипликаторов или нулевых остатков по умолчанию.
    Категории cash/receivables/inventory/other_assets/liabilities подтверждаются
    complete_categories отдельно, в том числе явно пустые. no_overlap_confirmed
    означает отсутствие двойного учёта и отнесение только доли текущего кабинета.
    Один economic balance/document = один evidence_id; банковские выплаты не равны
    прибыли/дебиторке. Запасы требуют exact SKU, owned=true, condition, units,
    unit_value и amount=units×unit_value; уценка/брак оцениваются отдельно.
    Не сохраняй автоматически оценку свободного запаса из API как актив.
    Для CSV/XLSX строк реестра используй business_import kind=balance с одной датой;
    полнота и отсутствие пересечений подтверждаются затем здесь по всем данным.
    Сценарии: выбранные profit_snapshot_ids точного кабинета, минимум 90 непрерывных
    дней проверенной чистой прибыли, явные low/base/high мультипликаторы,
    обоснование и annualization_accepted=true. Никаких рыночных значений по умолчанию.
    Годовая нормализация = прибыль/дни×365, equity sensitivity; деньги, долги и
    запасы не добавляются повторно. Меньше года истории — ограниченная надёжность.
    Не называй сценарий рыночной стоимостью. WB/Ozon не суммируются автоматически.
    assemble пересчитывает локально; saved возвращает старую версию без пересчёта.
    """
    if action not in ('settings','save_settings','assemble','saved') or market not in ('wb','ozon'):raise ValueError('Invalid valuation options')
    if as_of>datetime.now(timezone(timedelta(hours=3))).date():raise ValueError('Future balances are not confirmed assets')
    cabinet=active_cabinet(market);store=BusinessStore();ctx=book_context(market,cabinet,as_of)
    if action=='save_settings':
        if not confirmed or book is None:raise ValueError('Provide the full book and explicit confirmed=true after review')
        analyze_book(book,as_of)
        if active_cabinet(market)!=cabinet:raise ValueError('Active cabinet changed')
        identifier=store.save_snapshot(ctx,dict(book=book.model_dump(mode='json'),source='user_chat',recorded_at=datetime.now(timezone.utc).isoformat()),complete=True)
        return dict(status='settings_saved',input_snapshot_id=identifier,market=market,cabinet=cabinet,as_of=str(as_of))
    if book is not None:raise ValueError('book is accepted only by save_settings')
    if action=='settings':
        saved=store.latest_snapshot(ctx)
        return dict(market=market,cabinet=cabinet,as_of=str(as_of),input_snapshot_id=saved['id'] if saved else None,book=saved['payload']['book'] if saved else None)
    rctx={**ctx,'dataset':'business_valuation_v1'}
    if action=='saved':
        saved=store.latest_snapshot(rctx)
        return dict(status='saved',snapshot_id=saved['id'],view=saved['payload']) if saved else dict(status='not_saved')
    view=valuation_view(store,market,cabinet,as_of)
    identifier=store.save_snapshot(rctx,view,complete=True)
    return dict(status=view['status'],snapshot_id=identifier,view=view)
