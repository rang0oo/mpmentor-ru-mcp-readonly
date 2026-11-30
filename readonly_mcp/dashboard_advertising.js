(()=>{
 const $=id=>document.getElementById(id);
 const add=(parent,tag,text,cls)=>{const e=document.createElement(tag);e.textContent=text??'';if(cls)e.className=cls;parent.append(e);return e};
 const fmt=(v,unit='')=>v==null?'—':new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(Number(v))+unit;
 const scopes={cpc:'Ozon · оплата за клик',cpo_selected:'Ozon · выбранные товары',cpo_all_orders:'Ozon · все товары',ozon_ref_vk:'Ozon · внешний трафик VK',wb_fullstats:'WB · продвижение',wb_media:'WB · медийная реклама',ozon_cpc:'Ozon · оплата за клик',ozon_cpo_selected:'Ozon · выбранные товары',ozon_cpo_all:'Ozon · все товары'};
 const columns=[['expense_rub','Расходы, ₽'],['views','Показы'],['clicks','Клики'],['carts','Корзины'],['attributed_orders','Рекламные заказы'],['attributed_units','Товары в заказах'],['ctr_percent','CTR, %'],['click_to_cart_percent','Клик → корзина, %'],['click_to_order_percent','Клик → заказ, %'],['cart_to_order_percent','Корзина → заказ, %'],['cpc_rub','CPC, ₽'],['cpo_rub','Стоимость заказа, ₽']];
 const section=$('view-ads'),root=document.createElement('div');root.className='ad-explorer';root.id='ad-explorer';
 const legacy=document.createElement('details');legacy.className='ad-source-details';add(legacy,'summary','Исходные таблицы и сверка рекламных расходов');while(section.firstChild)legacy.append(section.firstChild);section.append(root,legacy);
 let context=null,query='',sort='expense_rub';const opened=new Set();let scope='';
 function table(parent,label,rows,identity,fields=columns){
  if(!rows.length){add(parent,'p','Нет строк в сохранённом источнике.','muted');return}
  const wrap=add(parent,'div','','ad-table-scroll');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label',label);
  const t=add(wrap,'table');add(t,'caption',label);const header=t.createTHead().insertRow();add(header,'th',identity.label).scope='col';for(const [,title] of fields)add(header,'th',title).scope='col';const body=t.createTBody();
  for(const row of rows){const tr=body.insertRow(),th=add(tr,'th','');th.scope='row';identity.render(th,row);for(const [key] of fields)add(tr,'td',fmt(row[key]))}
 }
 function exportQueries(rows,id){
  const fields=[['cluster','Поисковый кластер'],['sku','SKU'],...columns];
  const escape=v=>'"'+(/^[\s]*[=+@-]/.test(String(v??''))?"'":'')+String(v??'').replaceAll('"','""')+'"';
  const lines=[fields.map(([,label])=>label),...rows.map(r=>fields.map(([key])=>r[key]))].map(r=>r.map(escape).join(';'));
  const url=URL.createObjectURL(new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='campaign-'+id+'-queries.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
 }
 function sortRows(rows){return [...rows].sort((a,b)=>{const x=a[sort],y=b[sort];if(x==null)return y==null?0:1;if(y==null)return -1;return Number(y)-Number(x)||String(a.cluster??a.sku).localeCompare(String(b.cluster??b.sku),'ru')})}
 function buildCampaign(parent,c,queries){
  const identity=String(c.campaign_id),node=add(parent,'details','','ad-campaign');node.dataset.campaign=identity;const head=add(node,'summary','');
  const name=add(head,'span',c.name||'Кампания #'+identity,'ad-campaign-name');add(name,'small',(scopes[c.scope]||c.scope||'Источник не сопоставлен')+' · ID '+identity);
  const figures=add(head,'span','','ad-campaign-figures');add(figures,'strong',fmt(c.control_expense_rub,' ₽'));add(figures,'small',fmt(c.metrics?.clicks)+' кликов · '+fmt(c.metrics?.attributed_orders)+' рекламных заказов');
  const content=add(node,'div','','ad-campaign-body');let built=false;
  function populate(){if(built)return;built=true;
   add(content,'p','Контроль: '+fmt(c.control_expense_rub,' ₽')+' · детализация: '+fmt(c.detailed_expense_rub,' ₽')+' · не распределено по SKU: '+fmt(c.unallocated_expense_rub,' ₽')+'. '+(c.reconciled?'Контроль и детализация сверены.':'Есть пробелы или расхождения источников.'),'ad-coverage');
   const m=c.metrics||{};const funnel=add(content,'dl','','ad-funnel');for(const [key,label] of [['views','Показы'],['clicks','Клики'],['carts','Корзины'],['attributed_orders','Рекламные заказы']]){const item=add(funnel,'div');add(item,'dt',label);add(item,'dd',fmt(m[key]))}
   add(content,'p','Воронка и показатели ниже — рекламная атрибуция, не фактические выкупы. Прочерк означает отсутствие данных. Разные уровни детализации не складываются.','muted');
   if(context.market==='wb'){
    add(content,'h3','Поисковые кластеры · '+queries.length);
    add(content,'p','Кластер объединяет похожие поисковые формулировки. Строки разделены по SKU; раскройте запрос, чтобы увидеть дни. Показы и выручка запроса могут отсутствовать: тогда CTR, ДРР и ROAS не определены.','muted');
    if(c.query_status==='invalid')add(content,'p','Даты или идентификаторы поисковых данных не прошли проверку. Эти строки не показаны.','ad-data-warning');
    else if(c.query_status!=='ok')add(content,'p','Поисковые данные загружены не полностью или отсутствуют в сохранённом отчёте. Доступные строки не означают полный охват кампании.','ad-data-warning');
    if(c.cluster_coverage?.length){const cov=add(content,'details','','ad-coverage-details');add(cov,'summary','Охват поисковых кластеров и остаток расходов');table(cov,'Расходы кластеров уже входят в кампанию',c.cluster_coverage,{label:'SKU',render:(p,r)=>add(p,'span',r.sku)},[['reported_cluster_expense_rub','Показанные кластеры, ₽'],['outside_reported_clusters_rub','Вне показанных кластеров, ₽']]);add(cov,'p','Остаток не считается автоматически расходом рекомендаций.','muted')}
    if(queries.length){const exportButton=add(content,'button','Запросы в CSV');exportButton.type='button';exportButton.onclick=()=>exportQueries(queries,identity)}
    table(content,'Воронка по поисковым кластерам за период',sortRows(queries),{label:'Запрос / SKU',render:(p,r)=>{const detail=add(p,'details','','ad-query');const title=add(detail,'summary',r.cluster);add(title,'small','SKU '+r.sku);let loaded=false;detail.ontoggle=()=>{if(!detail.open||loaded)return;loaded=true;table(detail,'Запрос по дням · '+r.cluster,r.days||[],{label:'Дата',render:(cell,d)=>add(cell,'span',d.date)},[...columns,['avg_position','Средняя позиция']])}}});
   }else{add(content,'p','Ozon: показана доступная детализация кампании по товарам и дням. Поисковые запросы и их воронка в этом подключении отсутствуют.','muted')}
   const products=add(content,'details','','ad-subsection');add(products,'summary','Товары кампании · '+(c.products||[]).length);table(products,'Реклама по SKU внутри кампании',sortRows(c.products||[]),{label:'SKU',render:(p,r)=>add(p,'span',r.sku)});
   const days=add(content,'details','','ad-subsection');add(days,'summary','Дневная статистика кампании · '+(c.days||[]).length);table(days,'Дневные строки источника, без повторного суммирования',c.days||[],{label:'Дата / SKU',render:(p,r)=>{add(p,'span',r.date);add(p,'small','SKU '+(r.sku??'не указан'))}});
  }
  node.ontoggle=()=>{if(node.open){opened.add(identity);populate()}else opened.delete(identity)};
  if(opened.has(identity)||query){node.open=true;populate()}
 }
 function renderList(){
  const list=$('ad-campaign-list');list.replaceChildren();let count=0;const needle=query.toLocaleLowerCase();
  for(const c of [...(context.current.advertising?.campaigns||[])].sort((a,b)=>Number(b.control_expense_rub??0)-Number(a.control_expense_rub??0))){
   const campaignMatch=[c.campaign_id,c.name].filter(Boolean).join(' ').toLocaleLowerCase().includes(needle);
   const matches=r=>[r.cluster,r.sku].filter(Boolean).join(' ').toLocaleLowerCase().includes(needle);
   const queries=(c.queries||[]).filter(r=>!needle||campaignMatch||matches(r));
   if(needle&&!campaignMatch&&!queries.length&&!(c.products||[]).some(matches))continue;
   buildCampaign(list,c,queries);count++;
  }
  $('ad-campaign-count').textContent='Кампаний: '+count+' из '+(context.current.advertising?.campaigns||[]).length;
  if(!count)add(list,'p',query?'По этому поиску кампаний нет.':context.current.advertising?.reason||'В сохранённом отчёте нет кампаний. Обновите рекламный источник за выбранный период.','muted');
 }
 window.addEventListener('dashboard-rendered',event=>{
  context=event.detail;const next=context.market+JSON.stringify(context.data.view.period);if(scope!==next){scope=next;query='';opened.clear()}
  root.replaceChildren();const period=context.data.view.period,ad=context.current.advertising||{};
  add(root,'p',(context.market==='wb'?'Wildberries':'Ozon')+' · '+period.date_from+' — '+period.date_to+' · рекламный источник #'+(ad.source_snapshot_id??'—'),'muted');
  const controls=add(root,'div','','ad-explorer-controls'),search=add(controls,'input');search.type='search';search.value=query;search.placeholder='Кампания, запрос или SKU';search.setAttribute('aria-label','Поиск рекламной кампании, запроса или SKU');search.oninput=()=>{query=search.value;renderList()};
  const label=add(controls,'label','Порядок детализации '),select=add(label,'select');select.setAttribute('aria-label','Сортировка запросов и товаров');for(const [value,text] of [['expense_rub','По расходам'],['clicks','По кликам'],['attributed_orders','По заказам'],['cpo_rub','По стоимости заказа']]){const option=add(select,'option',text);option.value=value}select.value=sort;select.onchange=()=>{sort=select.value;renderList()};
  const expand=add(controls,'button','Раскрыть кампании');expand.type='button';expand.onclick=()=>{for(const c of ad.campaigns||[])opened.add(String(c.campaign_id));renderList()};
  const collapse=add(controls,'button','Свернуть кампании');collapse.type='button';collapse.onclick=()=>{opened.clear();for(const node of root.querySelectorAll('.ad-campaign'))node.open=false};
  add(root,'p','','muted').id='ad-campaign-count';add(root,'div','','ad-campaign-list').id='ad-campaign-list';renderList();
  const formulas=add(root,'details','','ad-subsection');add(formulas,'summary','Источники и формулы показателей');add(formulas,'p','WB: fullstats и поисковые кластеры normquery/stats; Ozon: сохранённые отчёты Performance по доступному инструменту. CTR = клики / показы × 100%; CPC = расходы / клики; стоимость заказа = расходы / рекламные заказы. Конверсии = число событий следующего этапа / предыдущего × 100%. За период сначала суммируются счётчики, затем рассчитываются отношения. При нулевой базе или неполном счётчике результат неизвестен. Атрибуция и даты отчётов могут различаться; это не когортная воронка фактических выкупов.');
 });
})();
