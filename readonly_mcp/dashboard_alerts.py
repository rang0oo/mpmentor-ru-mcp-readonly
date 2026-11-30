"""Versioned alert policy. Thresholds are settings, never missing business facts."""
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field


class AlertThresholds(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    low_margin_percent: Decimal = Field(default=Decimal(15), ge=0, le=100)
    max_logistics_share_percent: Decimal = Field(default=Decimal(25), ge=0, le=1000)
    sales_drop_percent: Decimal = Field(default=Decimal(25), ge=0, le=100)
    stock_cover_days: Decimal = Field(default=Decimal(7), ge=0, le=365)
    max_drr_percent: Decimal = Field(default=Decimal(20), ge=0, le=1000)
    min_buyout_percent: Decimal = Field(default=Decimal(70), ge=0, le=100)
    commission_rise_pp: Decimal = Field(default=Decimal(3), ge=0, le=100)
    withholding_rise_rub: Decimal = Field(default=Decimal(500), ge=0)
    min_sample_units: int = Field(default=10, ge=1, le=100000)
    min_cohort_resolution_percent: Decimal = Field(default=Decimal(95), ge=0, le=100)
    max_stock_age_hours: int = Field(default=48, ge=1, le=720)


def ratio(a, b):
    return a*100/b if a is not None and b is not None and b>0 else None


def evaluate_product(facts, thresholds):
    t=thresholds; f=facts; rows=[]
    def check(rule,title,value,limit,below,unit,action,reason='',certainty='confirmed'):
        status='unknown' if value is None else ('triggered' if (value<limit if below else value>limit) else 'clear')
        rows.append(dict(rule=rule,title=title,sku=f['sku'],article=f.get('article'),period=f['period'],
            status=status,certainty=certainty,reason=reason or ('Недостаточно проверенных данных' if value is None else ''),
            evidence=dict(value=str(value) if value is not None else None,threshold=str(limit),unit=unit,
                          operator='<' if below else '>',sources=f.get('sources',{})),action=action))
    check('negative_profit','Отрицательная полная прибыль',f.get('profit'),Decimal(0),True,'RUB',
          'Проверьте цену и структуру затрат; оцените экономику перед изменением продвижения.', 'Нужна подтверждённая полная прибыль SKU без нераспределённых затрат')
    check('low_margin','Низкая маржинальность',ratio(f.get('profit'),f.get('revenue')),t.low_margin_percent,True,'percent',
          'Проверьте цену, комиссии и себестоимость.', 'Нужны полная прибыль SKU и положительная финансовая выручка')
    check('high_logistics','Высокая доля прямой логистики',ratio(f.get('logistics'),f.get('revenue')),t.max_logistics_share_percent,False,'percent',
          'Проверьте габариты, схемы и склады; общая логистика кабинета в долю не распределена.', 'Нужна сверенная прямая логистика SKU и положительная выручка')
    previous=f.get('previous_sold_units'); current=f.get('sold_units')
    decline=ratio(previous-current,previous) if previous is not None and previous>=t.min_sample_units and current is not None else None
    check('sales_decline','Падение финансовых продаж',decline,t.sales_drop_percent,False,'percent',
          'Сравните наличие, рекламу и даты финансового признания; падение не доказывает причину.', 'Нужны сопоставимые соседние периоды и достаточное число продаж в предыдущем')
    check('low_stock','Низкое оценочное покрытие FBW/FBO',f.get('stock_estimate_days'),t.stock_cover_days,True,'days',
          'Проверьте свежие остатки по схемам и сроки поставки. Спрос без коррекции отсутствия, FBS не объединён.',
          f.get('stock_reason','Нужны свежие основные остатки и наблюдаемый спрос'),certainty='estimate')
    drr=ratio(f.get('ad_expense'),f.get('ordered_amount')) if f.get('orders') is not None and f['orders']>=t.min_sample_units else None
    check('high_drr','Высокий полный ДРР к заказам',drr,t.max_drr_percent,False,'percent',
          'Разберите кампании и атрибуцию; оцените эффективность до изменения бюджета.', 'Нужны полное распределение рекламных расходов и достаточное число заказанных единиц')
    resolved=f.get('resolved_orders');resolution=f.get('cohort_resolution_percent')
    buyout=ratio(f.get('resolved_buyouts'),resolved) if resolved is not None and resolved>=t.min_sample_units and resolution is not None and resolution>=t.min_cohort_resolution_percent else None
    check('low_buyout','Низкий выкуп среди решённых заказов',buyout,t.min_buyout_percent,True,'percent',
          'Проверьте причины отмен и возвратов, качество карточки и товара.', 'Когорта недостаточно завершена, мала или не подтверждена источником')
    share=f.get('commission_share');old_share=f.get('previous_commission_share')
    delta=share-old_share if share is not None and old_share is not None else None
    deductions=f.get('deductions');old_deductions=f.get('previous_deductions')
    change=deductions-old_deductions if deductions is not None and old_deductions is not None else None
    check('fee_change','Рост прямых комиссий или удержаний',delta,t.commission_rise_pp,False,'percentage_points',
          'Откройте исходные операции и проверьте тарифы/состав удержаний. Изменение доли не доказывает смену тарифа.', 'Нужны сопоставимые сверенные финансы обоих периодов')
    row=rows[-1];row['evidence'].update(withholding_delta_rub=str(change) if change is not None else None,withholding_threshold_rub=str(t.withholding_rise_rub))
    if change is not None and change>t.withholding_rise_rub:row['status']='triggered'
    elif change is None and row['status']=='clear':row['status']='unknown'
    for row in rows:
        if row['status']!='unknown':row['reason']=''
    return rows
