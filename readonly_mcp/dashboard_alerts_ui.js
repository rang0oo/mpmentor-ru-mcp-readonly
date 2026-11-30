(()=>{
 const $=id=>document.getElementById(id);
 const add=(parent,tag,text)=>{const node=document.createElement(tag);node.textContent=text;parent.append(node);return node};
 const fmt=value=>value==null?'—':new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(Number(value));
 const units={RUB:' ₽',percent:'%',percentage_points:' п.п.',days:' дн.'};
 const settings={low_margin_percent:['Маржинальность ниже, %',100],max_logistics_share_percent:['Прямая логистика выше, %',1000],sales_drop_percent:['Продажи упали более чем, %',100],stock_cover_days:['Покрытие основных запасов ниже, дней',365],max_drr_percent:['Полный ДРР к заказам выше, %',1000],min_buyout_percent:['Выкуп решённых заказов ниже, %',100],commission_rise_pp:['Рост доли комиссии выше, п.п.',100],withholding_rise_rub:['Рост удержаний выше, ₽',null],min_sample_units:['Минимальная выборка, единиц',100000],min_cohort_resolution_percent:['Завершённость когорты не менее, %',100],max_stock_age_hours:['Максимальный возраст остатков, часов',720]};
 let current;
 function renderRows(){
  const rows=(current?.signals||[]).filter(r=>$('alert-kind').value==='all'||r.certainty===$('alert-kind').value);$('alert-rows').replaceChildren();
  for(const row of rows){const tr=add($('alert-rows'),'tr','');const th=add(tr,'th',row.article||row.sku);th.scope='row';add(th,'small','SKU '+row.sku);const title=add(tr,'td',row.title);add(title,'small',row.certainty==='estimate'?'Оценочный риск':'Подтверждённый сигнал');
   const e=row.evidence,cell=add(tr,'td','');add(cell,'p',e.value==null?'Основная доля не рассчитана; см. изменение удержаний':fmt(e.value)+(units[e.unit]||'')+' '+e.operator+' '+fmt(e.threshold)+(units[e.unit]||''));
   if(row.rule==='fee_change')add(cell,'p','Изменение прямых удержаний: '+fmt(e.withholding_delta_rub)+' ₽; порог '+fmt(e.withholding_threshold_rub)+' ₽');
   add(cell,'small',row.period.date_from+' — '+row.period.date_to);if(e.previous_period)add(cell,'small','Сравнение: '+e.previous_period.date_from+' — '+e.previous_period.date_to);
   if(row.rule==='low_stock'&&e.stock_observed_at)add(cell,'small','Снимок основных запасов: '+e.stock_observed_at);
   const detail=add(cell,'details','');add(detail,'summary','Источники и формула');add(detail,'p',({negative_profit:'Подтверждённая полная прибыль SKU < 0',low_margin:'Полная прибыль / выручка × 100',high_logistics:'Прямая логистика / финансовая выручка × 100',sales_decline:'(Продажи прошлого периода − текущие) / прошлые × 100',low_stock:'Доступные FBW/FBO / средние заказы за календарный день; FBS и дни отсутствия не скорректированы',high_drr:'Полные рекламные расходы SKU / заказы в рублях × 100',low_buyout:'Выкупы / (выкупы + отмены) × 100 в достаточно завершённой когорте',fee_change:'Изменение доли прямой комиссии в выручке, п.п., или увеличение прямых удержаний, ₽'})[row.rule]);
   for(const [name,source] of Object.entries(e.sources||{}))if(source?.snapshot_id)add(detail,'p',name+' · снимок #'+source.snapshot_id);
   add(tr,'td',row.action);
  }
  if(!rows.length){const cell=add(add($('alert-rows'),'tr',''),'td','Нет сигналов выбранного типа. Проверьте ниже, какие показатели недоступны.');cell.colSpan=4}
 }
 $('alert-kind').onchange=renderRows;
 $('apply-alert-settings').onclick=()=>{
  const values={};for(const key of Object.keys(settings)){const input=$('alert-setting-'+key);if(!input?.reportValidity())return;values[key]=['min_sample_units','max_stock_age_hours'].includes(key)?Number(input.value):input.value}
  $('alert-settings-status').textContent='Подготовлен явный пересчёт порогов. Результат — в блоке изменения отчёта выше.';
  window.dispatchEvent(new CustomEvent('dashboard-alert-settings',{detail:values}));
 };
 window.addEventListener('dashboard-rendered',event=>{
  current=event.detail.current.alerts;const counts=current?.counts||{};
  $('alert-summary').textContent=current?'Товаров в выборке: '+current.evaluated_products+'. Сигналов: '+counts.triggered+'. Непроверенных условий: '+counts.unknown+'. Проверок без превышения: '+counts.clear+'.':'Для сохранённой версии правила ещё не рассчитаны. Пересоберите отчёт в чате.';
  $('alert-gaps').replaceChildren();for(const gap of current?.gaps||[]){const item=add($('alert-gaps'),'li',gap.title+': '+gap.reason+' · SKU: '+gap.skus.length);const detail=add(item,'details','');add(detail,'summary','Показать SKU');add(detail,'p',gap.skus.join(', '))}
  if(current&&!current.gaps.length)add($('alert-gaps'),'li',current.evaluated_products?'Все условия проверены в пределах указанной выборки. Это не прогноз будущих результатов.':'Нет подтверждённой выборки товаров для проверки.');
  $('alert-settings').replaceChildren();for(const [key,[label,max]] of Object.entries(settings)){if(current?.thresholds?.[key]==null)continue;const field=add($('alert-settings'),'label',label);const input=add(field,'input','');input.id='alert-setting-'+key;input.type='number';input.required=true;input.min=['min_sample_units','max_stock_age_hours'].includes(key)?'1':'0';input.step=['min_sample_units','max_stock_age_hours'].includes(key)?'1':'any';if(max!=null)input.max=String(max);input.value=current.thresholds[key]}
  $('apply-alert-settings').disabled=!current;$('alert-settings-status').textContent=current?(current.threshold_snapshot_id?'Сохранённая версия порогов #'+current.threshold_snapshot_id:'Начальная версия порогов; пользовательские настройки пока не сохранены.') :'';
  renderRows();
 });
})();
