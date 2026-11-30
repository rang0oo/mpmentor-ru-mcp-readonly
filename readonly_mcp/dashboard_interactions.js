(()=>{
 const $=id=>document.getElementById(id);
 const fmt=v=>v==null?'—':new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(Number(v));
 const add=(parent,tag,text)=>{const el=document.createElement(tag);el.textContent=text;parent.append(el);return el};
 let context,section='overview',request=200,pending=null;
 const sections={overview:'Обзор',daily:'По дням',products:'Товары',ads:'Реклама',alerts:'Требуют внимания',quality:'Качество данных'};
 function navigate(name){section=name;for(const key of Object.keys(sections)){$('view-'+key).hidden=key!==name;document.querySelector('[data-section="'+key+'"]').setAttribute('aria-pressed',String(key===name))}}
 for(const [key,label] of Object.entries(sections)){const b=add($('sections'),'button',label);b.type='button';b.dataset.section=key;b.onclick=()=>navigate(key)}
 function rows(id,values){const body=$(id);body.replaceChildren();for(const valuesRow of values){const tr=add(body,'tr','');valuesRow.forEach((value,index)=>{const cell=add(tr,index?'td':'th',value??'—');if(!index)cell.scope='row'})}if(!values.length){const cell=add(add(body,'tr',''),'td','Нет доступных строк в этой версии отчёта');cell.colSpan=20}}
 function ads(ad){
  $('ads-note').textContent=ad.status==='unavailable'?(ad.reason||'Источник недоступен'):((ad.warning||'')+' '+(ad.allocation_complete?'Распределение SKU полное.':'Полные расходы SKU недоступны: есть общие или несопоставленные суммы.')+' Источник #'+ad.source_snapshot_id+'.');
  rows('campaign-rows',(ad.campaigns||[]).map(r=>[r.campaign_id,r.scope,fmt(r.control_expense_rub),fmt(r.detailed_expense_rub),fmt(r.unallocated_expense_rub),r.reconciled?'Сходится':'Есть пробелы']));
  rows('ad-product-rows',(ad.products||[]).flatMap(r=>{const scopes=Object.entries(r.metrics_by_scope||{});return (scopes.length?scopes:[['Нет детализации',{}]]).map(([scope,m])=>[r.sku,scope,fmt(r.direct_expense_rub),fmt(r.expense_rub),fmt(m.views),fmt(m.clicks),fmt(m.ctr_percent),fmt(m.cpc_rub),fmt(m.attributed_orders??m.attributed_units)])}));
  rows('ad-day-rows',(ad.days||[]).map(r=>[r.date,r.campaign_id,r.scope,r.sku,fmt(r.expense_rub)]));
 }
 function productFilter(){const brand=$('product-brand').value;let count=0;const query=$('search').value.toLocaleLowerCase();for(const row of $('product-rows').rows){row.hidden=!row.dataset.search.includes(query)||(brand&&row.dataset.brand!==brand);if(!row.hidden)count++}$('row-count').textContent=count?'Показано товаров: '+count:'Нет товаров по этому поиску.'}
 $('search').addEventListener('input',productFilter);$('product-brand').onchange=productFilter;
 function chart(days){
  let figure=$('revenue-chart');if(!figure){figure=add($('view-overview'),'figure','');figure.id='revenue-chart'}figure.replaceChildren();
  if(!days.length||days.some(d=>d.revenue==null)){add(figure,'figcaption','Динамика выручки недоступна для этой версии отчёта.');return}
  add(figure,'figcaption','Выручка по финансовым дням, ₽ · точные значения в разделе «По дням»');
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 800 180');svg.setAttribute('role','img');svg.setAttribute('aria-label','Выручка по финансовым дням');const max=Math.max(...days.map(d=>Math.abs(Number(d.revenue))),1),step=780/days.length;
  days.forEach((d,i)=>{const height=Math.abs(Number(d.revenue))/max*60,rect=document.createElementNS(ns,'rect');rect.setAttribute('x',10+i*step);rect.setAttribute('y',Number(d.revenue)>=0?85-height:85);rect.setAttribute('width',Math.max(2,step-8));rect.setAttribute('height',height);rect.setAttribute('fill',Number(d.revenue)<0?'#a12722':'#2058a0');const title=document.createElementNS(ns,'title');title.textContent=d.date+': '+fmt(d.revenue)+' ₽';rect.append(title);svg.append(rect);if(i%Math.ceil(days.length/8)!==0)return;const label=document.createElementNS(ns,'text');label.setAttribute('x',10+i*step);label.setAttribute('y',165);label.setAttribute('font-size','12');label.textContent=d.date.slice(5);svg.append(label)});figure.append(svg);
 }
 function sortable(bodyId){const table=$(bodyId).closest('table');for(const [index,th] of [...table.tHead.rows[0].cells].entries()){const label=th.textContent;th.replaceChildren();const button=add(th,'button',label);button.type='button';button.title='Сортировать';button.onclick=()=>{const asc=th.getAttribute('aria-sort')!=='ascending';for(const h of table.tHead.rows[0].cells)h.removeAttribute('aria-sort');th.setAttribute('aria-sort',asc?'ascending':'descending');const parse=t=>{if(t.trim()==='—')return null;const n=Number(t.replace(/[\s₽%]/g,'').replace(',','.'));return Number.isFinite(n)?n:t};const sorted=[...$(bodyId).rows].sort((a,b)=>{const x=parse(a.cells[index]?.textContent||'—'),y=parse(b.cells[index]?.textContent||'—');if(x==null)return y==null?0:1;if(y==null)return -1;const delta=typeof x==='number'&&typeof y==='number'?x-y:String(x).localeCompare(String(y),'ru',{numeric:true});return asc?delta:-delta});$(bodyId).append(...sorted)}}}
 for(const id of ['product-rows','daily-rows','campaign-rows'])sortable(id);
 for(const button of document.querySelectorAll('[data-export]'))button.onclick=()=>{const body=$(button.dataset.export),table=body.closest('table');const escape=value=>'"'+(/^[\s]*[=+@-]/.test(value)?"'":'')+value.replaceAll('"','""')+'"';const lines=[[...table.tHead.rows[0].cells].map(c=>{const copy=c.cloneNode(true);for(const d of copy.querySelectorAll('details'))d.remove();return copy.textContent}),...[...body.rows].filter(r=>!r.hidden).map(r=>[...r.cells].map(c=>{const copy=c.cloneNode(true);for(const d of copy.querySelectorAll('details'))d.remove();return copy.textContent}))].map(row=>row.map(escape).join(';'));const url=URL.createObjectURL(new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}));const a=add(document.body,'a','');a.href=url;a.download=button.dataset.export+'.csv';a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000)};
 function complete(message){pending=null;$('apply-report').disabled=false;$('apply-alert-settings').disabled=false;$('action-status').textContent=message}
 $('apply-report').onclick=()=>{
  if(!context){$('action-status').textContent='Сначала откройте отчёт в чате.';return}
  const from=$('date-from').value,to=$('date-to').value,days=(Date.parse(to)-Date.parse(from))/86400000+1;
  const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Moscow'}).format(new Date());
  if(!from||!to||days<1||days>31||to>=today){$('action-status').textContent='Выберите от 1 до 31 завершённого дня.';return}
  const args={date_from:from,date_to:to,action:'assemble',markets:[context.market],compare_previous:true,filters:{skus:$('filter-sku').value.trim()?[$('filter-sku').value.trim()]:[],seller_articles:$('filter-article').value.trim()?[$('filter-article').value.trim()]:[],brands:$('filter-brand').value.trim()?[$('filter-brand').value.trim()]:[]}};
  send(args);
 };
 function send(args){
  if(pending!=null){$('action-status').textContent='Дождитесь текущего пересчёта.';return}
  $('command').value='Вызови business_dashboard с параметрами '+JSON.stringify(args);$('command-wrap').hidden=false;
  if(window.parent===window){$('action-status').textContent='Автономный файл не подключён к MCP. Вставьте подготовленную команду в чат; текущие цифры не изменены.';return}
  pending=++request;$('apply-report').disabled=true;$('apply-alert-settings').disabled=true;$('action-status').textContent='Пересчитываю сохранённые источники…';window.parent.postMessage({jsonrpc:'2.0',id:pending,method:'tools/call',params:{name:'business_dashboard',arguments:args}},'*');const id=pending;setTimeout(()=>{if(pending===id)complete('Ответ ещё не получен. Используйте команду в чате; готовый отчёт сохранён.')},130000);
 }
 window.addEventListener('dashboard-alert-settings',event=>{if(!context)return;send({date_from:context.data.view.period.date_from,date_to:context.data.view.period.date_to,action:'assemble',markets:[context.market],compare_previous:true,filters:context.data.view.filters||{},alert_thresholds:event.detail});$('report-actions').open=true});
 $('copy-command').onclick=()=>{$('command').focus();$('command').select()};
 window.addEventListener('message',event=>{if(event.source!==window.parent||event.data?.id!==pending||pending==null)return;const rpc=event.data;let result=rpc.result?.structuredContent;if(!result&&rpc.result?.content?.[0]?.type==='text'){try{result=JSON.parse(rpc.result.content[0].text)}catch{}}
  if(rpc.error||rpc.result?.isError){complete('MCP не смог выполнить пересчёт. Используйте подготовленную команду в чате.');return}
  if(result?.view){window.dispatchEvent(new CustomEvent('dashboard-result',{detail:result}));complete('Сохранённые данные пересчитаны.')}else complete('Нет готовых данных для этой области. Запросите сбор в чате. Текущий отчёт сохранён.');
 });
 window.addEventListener('dashboard-rendered',event=>{context=event.detail;const {data,current}=context;
  for(const th of document.querySelectorAll('th[aria-sort]'))th.removeAttribute('aria-sort');
  $('date-from').value=data.view.period.date_from;$('date-to').value=data.view.period.date_to;
  for(const [id,key] of [['filter-sku','skus'],['filter-article','seller_articles'],['filter-brand','brands']])$(id).value=(data.view.filters?.[key]||[]).join(', ');
  const selected=$('product-brand').value;$('product-brand').replaceChildren();const all=add($('product-brand'),'option','Все бренды');all.value='';const brands=[...new Set((current.products||[]).map(r=>r.brand).filter(Boolean))].sort();for(const brand of brands)add($('product-brand'),'option',brand).value=brand;$('product-brand').disabled=!brands.length;if(!brands.length)all.textContent='Бренды не переданы источником';if(brands.includes(selected))$('product-brand').value=selected;
  $('quality-summary').textContent=(current.metrics||[]).filter(r=>r.value!=null).length+' из '+(current.metrics||[]).length+' показателей доступны. Пропуски раскрываются в паспортах показателей.';
  const definitions=$('definitions').parentElement;if(definitions.parentElement!==$('view-quality'))$('view-quality').append(definitions);
  for(const [index,row] of [...$('product-rows').rows].entries()){const product=current.products[index];const details=add(row.cells[0],'details','');add(details,'summary','Подробнее');add(details,'p',product.name||'Название не передано источником');add(details,'p',product.brand||'Бренд не передан источником');const select=add(details,'button','Выбрать SKU для расчёта');select.type='button';select.onclick=()=>{$('filter-sku').value=product.sku;$('filter-article').value='';$('filter-brand').value='';$('report-actions').open=true;$('report-actions').scrollIntoView({block:'start'})}}
  ads(current.advertising||{status:'unavailable'});chart(current.daily?.days||[]);productFilter();navigate(section);
 });
})();
