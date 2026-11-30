"""Current native stock reads with bounded immutable checkpoints; no customer data."""
from datetime import datetime,timezone
from readonly_mcp import collection
from readonly_mcp.inventory_analysis import normalize_wb,normalize_ozon,quantity
from readonly_mcp.ozon_identity import identifier


async def collect_inventory(market):
    from wb_mcp import server as wb
    from ozon_mcp import server as ozon
    server=wb if market=='wb' else ozon
    stamps=[];errors=[];raw=[]
    async def request(operation,body=None,path=None):
        spec=server.catalog.get(operation)
        if spec is None or spec.safety!='read':raise ValueError('Read-only stock source unavailable')
        async def fetch():
            response=await server.client.call_spec(spec,json_body=body,path_values=path)
            if not response.get('ok'):raise ValueError('Stock source unavailable: '+operation)
            return dict(data=response['data'],observed_at=datetime.now(timezone.utc).isoformat())
        result=await collection.read(['inventory_v1',operation,body,path],fetch)
        stamps.append(result['observed_at']);raw.append(dict(operation=operation,body=body,path=path,**result))
        return result['data']
    collection.set_phase('current_inventory')
    analytics={}
    if market=='ozon':
        items=[];cursor='';seen=set()
        for _ in range(200):
            body={'filter':{'visibility':'ALL'},'limit':1000}
            if cursor:body['cursor']=cursor
            page=await request('ozon_stocks_info',body);batch=page['items'];items.extend(batch)
            if not batch:break
            cursor=page.get('cursor')
            if not cursor or cursor in seen:raise ValueError('Missing or repeated Ozon stock cursor')
            seen.add(cursor)
        else:raise ValueError('Ozon stock page budget reached')
        rows=normalize_ozon(items)
        skus=sorted({r['sku'] for r in rows if r['scheme']=='fbo'})
        try:
            locations=set()
            for offset in range(0,len(skus),100):
                page=await request('ozon_post_v1_analytics_stocks',{'skus':skus[offset:offset+100]})
                for item in page['items']:
                    sku=identifier(item['sku']);key=(sku,str(item['warehouse_id']))
                    if sku not in skus or key in locations:raise ValueError('Duplicate or unrelated Ozon warehouse stock')
                    locations.add(key);target=analytics.setdefault(sku,{})
                    for field in ('available_stock_count','transit_stock_count','return_from_customer_stock_count','outbound_pending_delivery','inbound_replenishment'):
                        if field in item:target[field]=target.get(field,0)+quantity(item[field])
        except (ValueError,KeyError,TypeError):errors.append('ozon_warehouse_analytics_unavailable_or_invalid');analytics={}
    else:
        items=[]
        for offset in range(0,200000,1000):
            page=await request('wb_post_api_analytics_stocks_report_wb_warehouses',{'limit':1000,'offset':offset})
            batch=page['data']['items'];items.extend(batch)
            if len(batch)<1000:break
            await collection.sleep(21)
        else:raise ValueError('WB stock page budget reached')
        rows=normalize_wb(items)
        try:
            warehouses=await request('wb_fbs_warehouses');cards=[];cursor={'limit':100};seen=set()
            for _ in range(200):
                page=await request('wb_content_cards_list',{'settings':{'cursor':cursor,'filter':{'withPhoto':-1}}})
                batch=page['cards'];cards.extend(batch)
                if len(batch)<100:break
                next_cursor=page['cursor'];key=(next_cursor['updatedAt'],next_cursor['nmID'])
                if key in seen:raise ValueError('Repeated WB catalog cursor')
                seen.add(key);cursor={'limit':100,'updatedAt':key[0],'nmID':key[1]}
            else:raise ValueError('WB card page budget reached')
            mapping={}
            for card in cards:
                for size in card['sizes']:
                    variant=identifier(size['chrtID']);sku=identifier(card['nmID'])
                    if variant in mapping and mapping[variant]!=sku:raise ValueError('Ambiguous WB size identity')
                    mapping[variant]=sku
            variants=sorted(mapping);fbs=[];locations=set()
            for warehouse in warehouses:
                warehouse_id=warehouse['id']
                for offset in range(0,len(variants),1000):
                    page=await request('wb_post_api_stocks_warehouseid',{'chrtIds':[int(v) for v in variants[offset:offset+1000]]},{'warehouseId':warehouse_id})
                    for item in page['stocks']:
                        variant=identifier(item['chrtId']);key=(str(warehouse_id),variant)
                        if variant not in mapping or key in locations:raise ValueError('Invalid WB FBS stock identity')
                        locations.add(key);fbs.append(dict(sku=mapping[variant],variant_id=variant,scheme='fbs',warehouse_id=str(warehouse_id),warehouse_name=warehouse.get('name'),available=quantity(item['amount']),reserved=None,present=None,incoming_supply=None,to_customer=None,from_customer=None))
            rows.extend(fbs)
        except (ValueError,KeyError,TypeError):errors.append('wb_fbs_stock_unavailable_or_invalid')
    return dict(rows=rows,analytics_by_sku=analytics,raw=raw,observed_from=min(stamps),observed_to=max(stamps),
        quality=dict(errors=errors,primary_source_complete=True,fbs_warehouse_totals_may_overlap=True))
