"""Offline HTML export using the existing compact RNP table language."""
from html import escape
from decimal import Decimal
from datetime import datetime,timezone,timedelta


def render_dashboard(report):
    def text(value):return escape(str(value)) if value is not None else '—'
    def number(value):
        if value is None:return '—'
        return text(f'{Decimal(str(value)):,.1f}'.rstrip('0').rstrip('.').replace(',',' ').replace('.',','))
    market='Wildberries' if report['market']=='wb' else 'Ozon'
    observed=datetime.fromisoformat(report['stock_observed_to'].replace('Z','+00:00')).astimezone(timezone(timedelta(hours=3))).strftime('%d.%m.%Y %H:%M')+' МСК'
    rows=[]
    for row in sorted(report['products'],key=lambda r:(r.get('identity',{}).get('kind')=='discounted',Decimal(str(r.get('days_cover_at_observed_speed'))) if r.get('days_cover_at_observed_speed') is not None else Decimal('Infinity'),r['sku'])):
        label=row.get('article') or row['sku'];discount=row.get('identity',{}).get('kind')=='discounted'
        stock=row.get('available_primary');active=(stock or 0)>0 or Decimal(str(row.get('ordered_units') or 0))>0
        risk='Нет запаса' if stock==0 else ('Нет данных' if stock is None else 'В наличии')
        cover=row.get('days_cover_at_observed_speed');plan=row['plan'];units=plan.get('recommended_units')
        action=number(units)+' шт.' if units is not None else ('Уценка: отдельно' if discount else 'Нужны параметры')
        if plan.get('stockout_before_arrival'):action+=' · риск до прихода'
        reserves=[p.get('reserved') for p in row.get('stocks',[]) if p['scheme']==row['primary_scheme']]
        reserved=sum(reserves) if reserves and all(v is not None for v in reserves) else None
        seller='; '.join(f"{p.get('warehouse_name') or p.get('warehouse_id') or p['scheme']}: {p['available']}" for p in row.get('stocks',[]) if p['scheme'] in ('fbs','rfbs')) or '—'
        primary=[p for p in row.get('stocks',[]) if p['scheme']==row['primary_scheme']]
        def transit_sum(key):
            values=[p.get(key) for p in primary]
            return sum(values) if values and all(v is not None for v in values) else None
        to_customer=transit_sum('to_customer');from_customer=transit_sum('from_customer')
        if report['market']=='ozon':
            analytics=report.get('analytics_by_sku',{}).get(row['sku'],{})
            to_customer=analytics.get('outbound_pending_delivery');from_customer=analytics.get('return_from_customer_stock_count')
        movement=f"К покупателю: {number(to_customer)}; от покупателя: {number(from_customer)}"
        abc=(row.get('abc_revenue') or {}).get('abc');abc={'loss':'Отрицательная выручка','no_activity':'Нет выручки'}.get(abc,abc)
        rows.append(f'''<tr data-active="{int(active)}" data-search="{text(str(label)+' '+row['sku']+' '+str(row.get('name') or ''))}">
<th scope="row">{text(label)}<small>SKU {text(row['sku'])}{' · уценка' if discount else ''}</small></th>
<td>{number(stock)}<small>{risk}</small></td><td>{number(reserved)}</td><td>{text(seller)}</td>
<td>{movement}</td><td>{number(row.get('calendar_daily_orders'))}</td><td>{number(cover)}</td><td>{text(abc)}</td><td>{text(action)}</td></tr>''')
    warnings=''.join('<li>'+text(w)+'</li>' for w in report.get('warnings',[]))
    empty='<tr><td colspan="9">Нет сохранённых товаров. Загрузите РНП и остатки.</td></tr>' if not rows else ''
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Запасы и поставки · {market}</title><style>
:root{{font:15px system-ui,sans-serif;color:#20252b;background:#fff;--line:#dde1e6;--muted:#59636f;accent-color:#2058a0}}
*{{box-sizing:border-box}}body{{width:100%;max-width:1440px;margin:auto;padding:28px}}h1{{font-size:1.65rem;margin:0 0 8px}}h2{{font-size:1.15rem}}p{{max-width:85ch;line-height:1.5}}small{{display:block;color:var(--muted);font-weight:400;margin-top:4px}}.meta{{color:var(--muted);overflow-wrap:anywhere}}.controls{{display:flex;gap:20px;align-items:end;flex-wrap:wrap;margin:24px 0 12px}}label{{display:block}}input[type=search]{{display:block;margin-top:6px;font:inherit;padding:10px;border:1px solid #8793a1;border-radius:6px;width:300px;max-width:100%}}input[type=checkbox]{{width:18px;height:18px;vertical-align:middle}}:focus-visible{{outline:3px solid #2058a0;outline-offset:3px}}::selection{{background:#cfe1fb}}.table-scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}}caption{{text-align:left;color:var(--muted);padding:8px 0 16px}}th,td{{padding:14px 12px;border-bottom:1px solid var(--line);text-align:right;vertical-align:top}}thead th{{font-size:.8rem;color:var(--muted);font-weight:550}}th:first-child,td:last-child{{text-align:left}}tbody th{{min-width:145px}}td{{min-width:95px}}td:nth-child(4){{max-width:220px;font-size:.85rem}}tbody tr:hover{{background:#f4f7fa}}[hidden]{{display:none!important}}details{{margin-top:24px;max-width:95ch}}summary{{cursor:pointer;padding:12px 0}}li{{line-height:1.6;margin-bottom:6px}}.notice{{background:#f4f7fa;padding:16px;border-radius:6px}}@media(max-width:600px){{body{{padding:18px 12px}}h1{{font-size:1.35rem}}.controls{{display:block}}.controls label{{margin-bottom:14px}}input[type=search]{{width:100%}}th,td{{padding:12px 8px}}}}
</style></head><body>
<!-- Scoped extension of the existing RNP report: compact system typography, neutral tables, explicit missing data. Task: locate stock risks and missing planning inputs; no external assets or network. -->
<h1>Запасы и поставки · {market}</h1><p class="meta">{text(report['cabinet'])} · Спрос за {text(report['date_from'])} — {text(report['date_to'])}<br>Запасы получены: {text(observed)}</p>
<p class="notice">Дни запаса рассчитаны по наблюдаемой скорости заказов. Дни отсутствия товара не восстановлены. Для плана нужны подтверждённые спрос, сроки, кратность и приходы. Приходы без даты не вычитаются.</p>
<div class="controls"><label for="search">Найти артикул или SKU<input id="search" type="search" autocomplete="off" placeholder="Например, ball.3"></label><label><input type="checkbox" id="active" checked> Только с запасом или заказами</label></div>
<p id="count" aria-live="polite"></p><div class="table-scroll" tabindex="0" role="region" aria-label="Остатки товаров"><table><caption>FBW/FBO — основной запас. FBS показан отдельно; склады могут использовать общий физический запас. «—» означает отсутствие данных.</caption>
<thead><tr><th scope="col">Товар</th><th scope="col">Доступно FBW/FBO</th><th scope="col">Резерв</th><th scope="col">Остатки FBS</th><th scope="col">В пути и возвраты</th><th scope="col">Заказов в день</th><th scope="col">Дней запаса, оценка</th><th scope="col">ABC по выручке</th><th scope="col">План поставки</th></tr></thead><tbody>{''.join(rows)}{empty}</tbody></table></div>
<p class="meta">ABC по выручке: {'рассчитан по финансовой выручке после возвратов' if report['abc_revenue_status']=='available' else 'недоступен: финансовая база неполная'}. ABC по прибыли: {'рассчитан' if report['abc_profit_status']=='available' else 'нужна полная прибыль с себестоимостью и налогами'}.</p>
<details><summary>Методика и ограничения</summary><ul>{warnings}</ul><p>Даты запасов и спроса различаются. В пути и возвраты не добавляются к доступному запасу. Поставки здесь не создаются.</p></details>
<script>const search=document.querySelector('#search'),active=document.querySelector('#active'),rows=[...document.querySelectorAll('tr[data-search]')];function filter(){{let visible=0;for(const row of rows){{row.hidden=(!row.dataset.search.toLocaleLowerCase().includes(search.value.toLocaleLowerCase()))||(active.checked&&row.dataset.active!=='1');if(!row.hidden)visible++}}document.querySelector('#count').textContent=visible?'Показано товаров: '+visible+' из '+rows.length:'Нет товаров по выбранным условиям. Очистите поиск или отключите фильтр.'}}search.addEventListener('input',filter);active.addEventListener('change',filter);filter();</script></body></html>'''
