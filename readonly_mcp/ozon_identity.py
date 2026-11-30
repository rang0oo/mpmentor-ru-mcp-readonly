"""Native SKU identities. Similar names, articles and prices are never link evidence."""
import json
from readonly_mcp.business_store import encoded,scope
from readonly_mcp.marketplace_time import parse_timestamp

CONDITION_FIELDS=('condition_estimation','packaging_violation','warranty_type','reason_damaged',
    'comment_reason_damaged','defects','mechanical_damage','package_damage','shortage','repair','condition')


def identifier(value):
    text=str(value)
    if not text.isascii() or not text.isdigit() or str(int(text))!=text or text=='0':raise ValueError('Invalid Ozon SKU identity')
    return text


def index_catalog(items):
    result={}
    for item in items:
        product=identifier(item['id']);primary=identifier(item['sku'])
        if not isinstance(item.get('offer_id'),str) or not item['offer_id'] or item.get('currency_code')!='RUB':
            raise ValueError('Product identity requires seller article and RUB')
        for sku in {primary}|{identifier(s['sku']) for s in item.get('sources',[])}:
            if sku in result and (str(result[sku]['id']),result[sku]['offer_id'])!=(product,item['offer_id']):
                raise ValueError('Ozon SKU occurs in conflicting catalog products')
            result[sku]=item
    return result


def resolve_identities(requested,items,markdown_items,observed_at):
    parse_timestamp(observed_at);requested={identifier(s) for s in requested};catalog=index_catalog(items);links={}
    for row in markdown_items:
        sku=identifier(row['discounted_sku']);parent=identifier(row['sku'])
        if sku not in requested or sku in links or sku==parent:raise ValueError('Invalid or duplicate native discounted relation')
        for key in CONDITION_FIELDS:
            if row.get(key) is not None and not isinstance(row[key],str):raise ValueError('Invalid discount condition field')
        links[sku]=(parent,row)
    targets=requested|{p for p,_ in links.values()}|{identifier(catalog[s]['sku']) for s in requested if s in catalog}
    result={}
    for sku in sorted(targets):
        item=catalog.get(sku);link=links.get(sku)
        record=dict(sku=sku,status='unresolved',kind='unknown',parent_sku=None,
            product_id=str(item['id']) if item else None,seller_article=item['offer_id'] if item else None,
            name=item.get('name') if item else None,is_archived=item.get('is_archived') if item else None,
            observed_at=observed_at,condition={},inherit_parent_cost=False,
            source_methods=['/v3/product/info/list'] if item else [],verification='native_current')
        if link:
            parent,details=link;original=catalog.get(parent)
            record.update(kind='discounted',candidate_parent_sku=parent,
                condition={k:details[k] for k in CONDITION_FIELDS if details.get(k) is not None},
                source_methods=record['source_methods']+['/v1/product/info/discounted'],
                native_relation=dict(discounted_sku=sku,sku=parent))
            if original is not None and identifier(original['sku'])==parent and original.get('is_discounted') is False:
                record.update(status='confirmed',parent_sku=parent,parent_product_id=str(original['id']),
                    parent_article=original['offer_id'],parent_name=original.get('name'))
            else:record['reason']='parent_not_verified_in_seller_catalog'
        elif item is not None and item.get('is_discounted') is False:
            parent=identifier(item['sku'])
            record.update(status='confirmed',kind='standard' if sku==parent else 'source_variant',
                parent_sku=parent,parent_product_id=str(item['id']),parent_article=item['offer_id'])
        else:record['reason']='discount_parent_unresolved' if item and item.get('is_discounted') is True else 'not_returned_by_verified_sources'
        result[sku]=record
    return result


def merge_observation(previous,incoming):
    if previous and previous['status']=='conflict':
        return {**incoming,'status':'conflict','parent_sku':None,'reason':'historical_identity_conflict',
            'candidate_parents':sorted(set(previous.get('candidate_parents',[]))|{incoming['parent_sku']} if incoming.get('parent_sku') else set(previous.get('candidate_parents',[]))),
            'previous_observation_id':previous.get('observation_id')}
    if previous and previous['status']=='confirmed':
        if incoming['status']=='confirmed' and previous['parent_sku']!=incoming['parent_sku']:
            return {**incoming,'status':'conflict','parent_sku':None,'reason':'native_parent_changed',
                'candidate_parents':sorted({previous['parent_sku'],incoming['parent_sku']}),
                'previous_observation_id':previous.get('observation_id')}
        if incoming['status']=='unresolved':
            return {**{k:v for k,v in previous.items() if k!='observation_id'},
                'verification':'saved_not_reverified','last_verification_attempt_at':incoming['observed_at'],
                'last_verification_reason':incoming.get('reason'),'previous_observation_id':previous.get('observation_id')}
    return incoming


class IdentityRegistry:
    def __init__(self,store,cabinet):
        scope('ozon',cabinet);self.store=store;self.cabinet=cabinet
        with store.connection() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS product_identity_observations (
                id INTEGER PRIMARY KEY, market TEXT NOT NULL, cabinet TEXT NOT NULL,
                sku TEXT NOT NULL, payload TEXT NOT NULL, observed_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS product_identity_scope ON product_identity_observations(market,cabinet,sku,id);''')

    def load(self):
        result={}
        with self.store.connection() as db:
            for row in db.execute("SELECT id,sku,payload FROM product_identity_observations WHERE market='ozon' AND cabinet=? ORDER BY id DESC",(self.cabinet,)):
                if row['sku'] not in result:
                    result[row['sku']]={**json.loads(row['payload']),'observation_id':row['id']}
        return result

    def save(self,records):
        previous=self.load();merged={sku:merge_observation(previous.get(sku),r) for sku,r in records.items()}
        with self.store.connection() as db:
            for sku,record in merged.items():
                if identifier(sku)!=record['sku']:raise ValueError('Registry SKU identity mismatch')
                parse_timestamp(record['observed_at'])
                db.execute('INSERT INTO product_identity_observations(market,cabinet,sku,payload,observed_at) VALUES(?,?,?,?,?)',
                    ('ozon',self.cabinet,sku,encoded(record),record['observed_at']))
        return self.load()


def attach_identities(report,records):
    """Alternative family order view; never modifies native amounts, costs or totals."""
    from decimal import Decimal
    families={};seen=set()
    for row in report['products']:
        sku=identifier(row['sku'])
        if sku in seen:raise ValueError('Duplicate product SKU in identity view')
        seen.add(sku);record=records.get(sku)
        row['identity']=record or dict(sku=sku,status='not_checked',parent_sku=None)
        root=record.get('parent_sku') if record and record['status']=='confirmed' else None
        parent=records.get(root,{})
        if not (parent.get('status')=='confirmed' and parent.get('kind')=='standard' and parent.get('parent_sku')==root):root=sku
        family=families.setdefault(root,dict(primary_sku=root,member_skus=[],discounted_skus=[],
            parent_article=parent.get('seller_article') if root==parent.get('parent_sku') else None,
            ordered_units=[],ordered_rub=[],cost_inheritance=False,_members=[]))
        family['_members'].append(row)
        family['member_skus'].append(sku)
        if root!=sku and record and record.get('kind')=='discounted':family['discounted_skus'].append(sku)
        for field in ('ordered_units','ordered_rub'):family[field].append(row.get('funnel',{}).get(field))
    for family in families.values():
        members=family.pop('_members')
        def total(values):
            return format(sum((Decimal(str(v)) for v in values),Decimal(0)),'f') if all(v is not None for v in values) else None
        family['advertising']={key:total([(r.get('advertising') or {}).get(key) for r in members]) for key in ('expense_rub','direct_expense_rub')}
        for target,key in (('financial_net_sales_rub','revenue'),('financial_marketplace_net_rub','marketplace_net'),('profit_after_shared_rub','profit_after_shared')):
            family[target]=total([(r.get('profit') or {}).get(key) for r in members])
        family['sold_cogs_rub']=total([(r.get('profit') or {}).get('sold_cogs') if (r.get('profit') or {}).get('cost_complete') else None for r in members])
        family['financial_units']={key:total([(r.get('financial_units') or {}).get(key) for r in members]) for key in ('buyouts','returns')}
        for field in ('ordered_units','ordered_rub'):
            values=family[field]
            family[field]=format(sum((Decimal(str(v)) for v in values),Decimal(0)),'f') if all(v is not None for v in values) else None
    report['product_families']=list(families.values())
    report['product_family_view']='alternative_verified_family_totals; do not add to products; identity observed now; shared costs not reassigned'
