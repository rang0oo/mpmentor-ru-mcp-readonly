"""Versioned management metric definitions. Definitions do not certify input coverage."""
from copy import deepcopy
VERSION='dashboard_contract_v1'
FINANCE={'wb':'rrDate','ozon':'accrual_date'}
ORDER={'wb':'order_date','ozon':'order_date'}


def definition(identifier,label,unit,basis,formula,*,binding=None,checks=('source_complete',),kind='observed',signed=False,aggregation='sum',note=''):
    return dict(id=identifier,label=label,unit=unit,date_basis=dict(basis),formula=formula,formula_version='1',
        implementation='existing' if binding else 'contract_only',binding=binding,required_checks=list(checks),
        kind=kind,signed=signed,aggregation=aggregation,note=note)


_DEFINITIONS=[
 definition('ordered_amount','Заказы, ₽','RUB',ORDER,'sum(native order amounts)',binding='business_rnp.summary.ordered_rub'),
 definition('marketplace_net','После операций площадки, ₽','RUB',FINANCE,'sum(signed marketplace ledger entries)',binding='business_profit.summary.marketplace_net',checks=('source_complete','financial_reconciled'),signed=True,note='Начисленный финансовый итог, не банковская выплата и не прибыль.'),
 definition('net_profit','Подтверждённая управленческая прибыль, ₽','RUB',FINANCE,'marketplace_net - sold_cogs + recovered_return_cogs - external_expenses - confirmed_taxes',binding='business_profit.summary.profit',checks=('source_complete','financial_reconciled','costs_complete','return_recovery_complete','external_expenses_confirmed','taxes_confirmed','tax_settings_valid'),kind='derived',signed=True),
 definition('gross_profit','Валовая прибыль до расходов площадки, ₽','RUB',FINANCE,'net_revenue - sold_cogs + recovered_return_cogs',binding='business_profit.summary.gross_profit',checks=('source_complete','financial_reconciled','costs_complete','return_recovery_complete'),kind='derived',signed=True,note='Управленческое определение: все расходы площадки исключены; расчёт проверяет версии себестоимости и восстановление возвратов.'),
 definition('operating_profit','Операционная прибыль, ₽','RUB',FINANCE,'gross_profit + signed_operating_marketplace_effect - external_operating_expenses',binding='business_profit.summary.operating_profit',checks=('source_complete','financial_reconciled','operating_classification_complete','costs_complete','return_recovery_complete'),kind='derived',signed=True,note='Не равна автоматически profit_before_tax: внешний расход пока не классифицирован как операционный или финансовый.'),
 definition('payouts','Денежные выплаты продавцу, ₽','RUB',{'wb':'payout_date','ozon':'payout_date'},'sum(verified cash transfers to seller)',checks=('source_complete','cash_transfers_verified'),signed=True,note='Не подменять начислениями и суммой к перечислению.'),
]


def metric_definitions():return deepcopy(_DEFINITIONS)


def metric_definition(identifier):
    for row in _DEFINITIONS:
        if row['id']==identifier:return deepcopy(row)
    raise ValueError('Unknown dashboard metric')

COHORT={'wb':'cohort_order_date','ozon':'cohort_order_date'}
ADS={'wb':'advert_stat_date','ozon':'advert_stat_date'}
STOCK={'wb':'stock_observation_time','ozon':'stock_observation_time'}
BALANCE={'wb':'balance_at','ozon':'balance_at'}
FIN_CHECKS=('source_complete','financial_reconciled')
COST_CHECKS=FIN_CHECKS+('costs_complete','return_recovery_complete')
AD_CHECKS=('source_complete','advertising_reconciled')
_DEFINITIONS.extend([
 definition('ordered_units','Заказано, шт.','units',ORDER,'sum(native ordered units)',binding='business_rnp.summary.ordered_units'),
 definition('order_count','Число уникальных заказов','orders',ORDER,'count(distinct native customer order identity)',aggregation='nonadditive',note='Единицы, строки заказа и отправления не равны уникальным заказам. Нужен подтверждённый ключ.'),
 definition('financial_sales_units','Финансовые продажи, шт.','units',FINANCE,'sum(realized sale trade quantities)',binding='business_rnp.summary.financial_buyouts',checks=FIN_CHECKS),
 definition('financial_returns_units','Финансовые возвраты, шт.','units',FINANCE,'sum(realized return trade quantities)',binding='business_rnp.summary.financial_returns',checks=FIN_CHECKS),
 definition('gross_sales_amount','Финансовые продажи до возвратов, ₽','RUB',FINANCE,'sum(seller-price realized sales excluding return entries)',checks=FIN_CHECKS),
 definition('returns_amount','Финансовые возвраты, ₽','RUB',FINANCE,'sum(seller-price return amounts as signed income reversals)',checks=FIN_CHECKS,signed=True),
 definition('net_revenue','Выручка после возвратов, ₽','RUB',FINANCE,'sum(signed sales and return revenue entries)',binding='business_profit.summary.revenue',checks=FIN_CHECKS,signed=True),
 definition('cohort_buyouts','Наблюдаемые выкупы когорты, шт.','units',COHORT,'sum(observed buyout quantities of selected order cohort)',binding='business_rnp.summary.cohort_buyouts',checks=('source_complete','cohort_consistent')),
 definition('cohort_cancellations','Отмены когорты, шт.','units',COHORT,'sum(observed cancelled quantities of selected order cohort)',binding='business_rnp.summary.cohort_cancellations',checks=('source_complete','cohort_consistent')),
 definition('cohort_pending','Нерешённые единицы когорты, шт.','units',COHORT,'cohort ordered units - cohort buyouts - cohort cancellations',binding='business_rnp.summary.pending_units',checks=('source_complete','cohort_consistent'),kind='derived'),
 definition('buyout_share_of_orders','Выкуплено от заказанных единиц, %','percent',COHORT,'cohort buyouts / cohort ordered units * 100',binding='business_rnp.summary.buyout_share_of_orders_percent',checks=('source_complete','cohort_consistent','denominator_positive'),kind='derived',aggregation='recompute_ratio',note='Наблюдаемая доля, не окончательный процент выкупа нерешённой когорты.'),
 definition('buyout_resolved_percent','Выкуп среди решённых единиц, %','percent',COHORT,'cohort buyouts / (cohort buyouts + cohort cancellations) * 100',binding='business_rnp.summary.buyout_resolved_percent',checks=('source_complete','cohort_consistent','denominator_positive'),kind='derived',aggregation='recompute_ratio',note='Условная доля среди решённых, не вероятность выкупа всей когорты.'),
 definition('average_ordered_unit_price','Средняя сумма заказанной единицы, ₽','RUB',ORDER,'ordered_amount / ordered_units',kind='derived',checks=('source_complete','denominator_positive'),aggregation='recompute_ratio'),
 definition('average_order_value','Средний чек уникального заказа, ₽','RUB',ORDER,'ordered_amount / order_count',kind='derived',checks=('source_complete','unique_order_identity_verified','denominator_positive'),aggregation='recompute_ratio'),
 definition('sold_cogs','Себестоимость реализованных единиц, ₽','RUB',FINANCE,'sum(sold units * exact SKU cost effective on sale date)',binding='business_profit.summary.sold_cogs',checks=FIN_CHECKS+('costs_complete',)),
 definition('recovered_return_cogs','Восстановленная себестоимость возвратов, ₽','RUB',FINANCE,'sum(user-confirmed recovered COGS for exact return lines)',binding='business_profit.summary.recovered_return_cogs',checks=('source_complete','return_recovery_complete')),
 definition('external_expenses','Внешние расходы бизнеса, ₽','RUB',FINANCE,'sum(confirmed costs absent from marketplace ledger)',binding='business_profit.summary.external_expenses',checks=('source_complete','external_expenses_confirmed','no_duplicate_expenses'),signed=True),
 definition('confirmed_taxes','Подтверждённый налоговый расход, ₽','RUB',FINANCE,'sum(confirmed period taxes including VAT and corrections)',binding='business_profit.summary.taxes',checks=('source_complete','taxes_confirmed','tax_settings_valid'),signed=True),
 definition('profit_before_tax','Управленческая прибыль до налогов, ₽','RUB',FINANCE,'marketplace_net - sold_cogs + recovered_return_cogs - external_expenses',binding='business_profit.summary.profit_before_tax',checks=COST_CHECKS+('external_expenses_confirmed',),kind='derived',signed=True,note='Включает все классифицированные финансовые эффекты; не переименовывать в операционную прибыль.'),
 definition('estimated_tax_reserve','ПРОГНОЗ налогового расхода, ₽','RUB',FINANCE,'supported management tax reserve from effective user settings',binding='business_profit.summary.estimated_tax',checks=FIN_CHECKS+('costs_complete','tax_settings_valid','forecast_inputs_verified'),kind='estimate'),
 definition('estimated_profit','ПРОГНОЗ полной прибыли, ₽','RUB',FINANCE,'profit_before_tax - estimated_tax_reserve',binding='business_profit.summary.estimated_profit',checks=FIN_CHECKS+('costs_complete','tax_settings_valid','forecast_inputs_verified'),kind='estimate',signed=True),
 definition('margin_percent','Маржинальность подтверждённой прибыли, %','percent',FINANCE,'net_profit / net_revenue * 100',binding='business_profit.summary.margin_percent',checks=('profit_confirmed','denominator_positive'),kind='derived',signed=True,aggregation='recompute_ratio'),
 definition('roi_percent','ROI инвестированного капитала, %','percent',FINANCE,'period net_profit / explicitly defined invested capital * 100',checks=('profit_confirmed','invested_capital_confirmed','denominator_positive'),kind='derived',signed=True,aggregation='recompute_ratio',note='База капитала, горизонт и способ усреднения выбираются явно; это не рентабельность себестоимости и не ROMI.'),
 definition('advertising_stat_expense','Реклама по статистике, ₽','RUB',ADS,'sum(nonoverlapping campaign statistics controls)',binding='business_advertising.summary.expense_rub',checks=AD_CHECKS,signed=True,note='Не добавлять к финансовому расходу как вторую статью.'),
 definition('advertising_financial_expense','Реклама по финансовому признанию, ₽','RUB',FINANCE,'-sum(signed classified advertising ledger entries)',checks=FIN_CHECKS+('advertising_classification_complete',),signed=True,note='Мост статистики и признания — сверка, не дополнительный расход.'),
 definition('ad_impressions','Рекламные показы','impressions',ADS,'sum(impressions within verified nonoverlapping advertising scope)',checks=AD_CHECKS+('ad_scope_consistent',)),
 definition('ad_clicks','Рекламные клики','clicks',ADS,'sum(clicks within verified nonoverlapping advertising scope)',checks=AD_CHECKS+('ad_scope_consistent',)),
 definition('ad_orders','Атрибутированные рекламные заказы','orders',ADS,'native attributed orders in the declared attribution window',checks=AD_CHECKS+('attribution_verified',),aggregation='nonadditive'),
 definition('ctr_percent','CTR, %','percent',ADS,'ad_clicks / ad_impressions * 100',checks=AD_CHECKS+('ad_scope_consistent','denominator_positive'),kind='derived',aggregation='recompute_ratio'),
 definition('cpc','CPC, ₽','RUB',ADS,'advertising_stat_expense / ad_clicks',checks=AD_CHECKS+('ad_scope_consistent','denominator_positive'),kind='derived',aggregation='recompute_ratio'),
 definition('drr_orders_percent','ДРР в заказах, %','percent',ORDER,'advertising_stat_expense for same calendar window / ordered_amount * 100',binding='business_rnp.summary.drr_in_orders_percent',checks=('source_complete','advertising_reconciled','calendar_window_aligned','denominator_positive'),kind='derived',signed=True,aggregation='recompute_ratio'),
 definition('roas','ROAS атрибутированной выручки','ratio',ADS,'verified attributed revenue / matching advertising expense',checks=AD_CHECKS+('attribution_verified','denominator_positive'),kind='derived',aggregation='recompute_ratio'),
 definition('spp_percent','СПП Wildberries, %','percent',ORDER,'native verified WB customer discount on declared price base',checks=('source_complete','spp_available','price_base_verified'),aggregation='nonadditive',note='Только WB при доступности; разные скидки не смешиваются, Ozon — not_applicable.'),
 definition('available_stock','Доступный основной запас, шт.','units',STOCK,'WB quantity; Ozon present - reserved; one declared scheme',binding='business_inventory.products[].available_primary',checks=('stock_source_complete','stock_scope_consistent'),aggregation='snapshot'),
 definition('reserved_stock','Резерв, шт.','units',STOCK,'native reserved quantity within one declared scheme',checks=('stock_source_complete','stock_scope_consistent'),aggregation='snapshot',note='Отсутствующий резерв WB не равен нулю.'),
 definition('calendar_daily_orders','Заказов в единицах за календарный день','units_per_day',ORDER,'ordered_units / selected calendar days',binding='business_inventory.products[].calendar_daily_orders',checks=('source_complete','denominator_positive'),kind='derived',aggregation='recompute_ratio',note='Не спрос без дней отсутствия и не число уникальных заказов.'),
 definition('days_cover_observed','Дней запаса по наблюдаемым заказам','days',STOCK,'available_stock / explicitly referenced historical calendar_daily_orders',binding='business_inventory.products[].days_cover_at_observed_speed',checks=('stock_source_complete','stock_scope_consistent','demand_window_explicit','denominator_positive'),kind='estimate',aggregation='nonadditive'),
 definition('inventory_turnover_days','Историческая оборачиваемость, дней','days',FINANCE,'average historical stock / realized daily unit sales on matching scope',checks=('historical_stock_complete','sales_scope_consistent','denominator_positive'),kind='derived',aggregation='nonadditive'),
 definition('supply_recommended_units','Рекомендовано пополнить, шт.','units',STOCK,'ceil_to_pack(max(0, confirmed_daily_demand * (lead + review + safety) - available_stock - confirmed_unreceived_arrivals_by_target))',binding='business_inventory.products[].plan.recommended_units',checks=('stock_source_complete','planning_inputs_confirmed','arrivals_complete','identity_eligible'),kind='estimate',aggregation='nonadditive'),
 definition('forecast_ordered_units','Прогноз заказанных единиц','units',{'wb':'forecast_window','ozon':'forecast_window'},'mean ordered units of declared previous periods; explicit future horizon',binding='business_rnp.summary.forecast_ordered_units',checks=('history_complete','training_window_explicit'),kind='forecast',aggregation='nonadditive'),
 definition('inventory_asset_value','Подтверждённая оценка запасов, ₽','RUB',BALANCE,'sum(owned stock quantities * explicit dated valuation by SKU and condition)',binding='business_valuation.categories.inventory.amount',checks=('ownership_confirmed','inventory_scope_complete','valuation_inputs_confirmed'),aggregation='snapshot'),
 definition('cash','Денежные средства на дату, ₽','RUB',BALANCE,'sum(verified nonoverlapping cash account balances)',binding='business_valuation.categories.cash.amount',checks=('cash_balances_confirmed',),aggregation='snapshot',signed=True),
 definition('liabilities','Подтверждённые обязательства, ₽','RUB',BALANCE,'sum(verified liabilities without duplicated balances)',binding='business_valuation.categories.liabilities.amount',checks=('liabilities_confirmed',),aggregation='snapshot',signed=True),
 definition('business_value','Расчётная оценка бизнеса, ₽','RUB',BALANCE,'explicit valuation scenario with verified assets, liabilities or justified profit multiple',binding='business_valuation.net_assets_rub',checks=('valuation_inputs_confirmed','valuation_method_explicit'),kind='estimate',signed=True,aggregation='nonadditive',note='Не рыночная стоимость. Методы не складываются как независимые активы.'),
])
for identifier,label,category in [('commission','Комиссии, ₽','commission'),('logistics','Логистика, ₽','logistics'),('storage','Хранение, ₽','storage'),('acceptance','Приёмка, ₽','acceptance'),('acquiring','Эквайринг, ₽','acquiring'),('penalties','Штрафы, ₽','penalties')]:
    _DEFINITIONS.append(definition(identifier,label,'RUB',FINANCE,'-sum(signed '+category+' ledger entries)',binding='business_expenses.summary.by_category.'+category,checks=FIN_CHECKS,signed=True))

_DEFINITIONS.extend([
 definition('reverse_logistics','Обратная логистика, ₽','RUB',FINANCE,'-sum(explicitly classified reverse-logistics ledger entries)',checks=FIN_CHECKS+('logistics_direction_verified',),signed=True,note='Не выводить из общей логистики по догадке.'),
 definition('other_withholdings','Прочие удержания, ₽','RUB',FINANCE,'-sum(signed deductions ledger entries)',binding='business_expenses.summary.by_category.deductions',checks=FIN_CHECKS,signed=True,note='Неизвестное удержание не объявляется рекламой или операционным расходом без классификации.'),
 definition('allocated_sku_profit','Прибыль SKU после оценочного распределения, ₽','RUB',FINANCE,'direct SKU profit + shared profit effect allocated by explicit policy',binding='business_profit.by_sku[].profit_after_shared',checks=('profit_confirmed','shared_allocation_complete','allocation_policy_explicit'),kind='estimate',signed=True,note='Оценка распределения общих сумм; не подтверждённая фактическая прибыль SKU.'),
])
_EXISTING_DETAIL_BINDINGS={
 'advertising_financial_expense':'business_advertising.financial_bridge.summary.financial_advertising_rub',
 'ad_impressions':'business_advertising.products[].metrics_by_scope.<selected_scope>.views',
 'ad_clicks':'business_advertising.products[].metrics_by_scope.<selected_scope>.clicks',
 'ad_orders':'business_advertising.products[].metrics_by_scope.<selected_scope>.attributed_orders',
 'ctr_percent':'business_advertising.products[].metrics_by_scope.<selected_scope>.ctr_percent',
 'cpc':'business_advertising.products[].metrics_by_scope.<selected_scope>.cpc_rub',
 'reserved_stock':'business_inventory.products[].stocks[].reserved',
}
# Exact numerator/denominator roles preserve different clocks without hiding a mixed basis.
for row in _DEFINITIONS:
    if row['id'] in _EXISTING_DETAIL_BINDINGS:
        row.update(binding=_EXISTING_DETAIL_BINDINGS[row['id']],implementation='existing')
    row['requires_ad_scope']=bool(row.get('binding') and '<selected_scope>' in row['binding'])
    if row['requires_ad_scope']:row['required_checks'].append('metric_scope_selected')
    row['component_bases']={}
    if row['id']=='drr_orders_percent':
        row['component_bases']={'numerator':dict(bases=['advert_stat_date'],window='same'),'denominator':dict(bases=['order_date'],window='same')}
    if row['id']=='days_cover_observed':
        row['component_bases']={'denominator':dict(bases=['order_date'],window='historical')}
    if row['id']=='spp_percent':row['markets']=['wb']
    else:row['markets']=['wb','ozon']
    row['rounding']='retain source/Decimal precision; round for display only; ratios recomputed from totals'
    row['shared_cost_policy']='unallocated remains at cabinet; SKU full profit requires explicit complete allocation'
