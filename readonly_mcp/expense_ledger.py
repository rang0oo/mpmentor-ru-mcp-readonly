"""Non-overlapping source ledger. Signed cash effects are never added to their totals."""
from decimal import Decimal
from readonly_mcp.analytics import _number
from readonly_mcp.rnp_economics import OZON_PROMOTION_TYPES

ZERO = Decimal(0)
OZON_GROUPS = {
    'acquiring': {'Acquiring'},
    'storage': {'Placements','TemporaryPlacement','TemporaryPlacementsAgent','ReturnStorageInTheWarehouse','B2CTemporaryPlacement'},
    'acceptance': {'SupplyInbound','MicroFulfillmentSupply','PackageUnitProcessing','CrossDockHandlingAtDropOff','CrossDockPartnerHandling'},
    'logistics': {'Logistic','LastMile','LastMileCourier','LastMilePickUpPoint','Shipment',
        'BackwardShipment','ReturnFlowLogistic','CrossDock','CrossDockPickUpCourierDelivery',
        'DeliveryToHandoverPlaceByOzon','SellerReturns','SellerReturnDelivery','Replenishment',
        'PickUpPointReturnAcceptance','ClientReturn','Cancellation','PartialReturn','Fulfillment',
        'Drop-Off','Drop-Off Agent','Pick-Up','PickUpCourierArrangement','PickUpCourierDelivery',
        'CourierPickUpByOzon','CourierPickUpReinvoice','MicroFulfillmentPicking'},
    'advertising': OZON_PROMOTION_TYPES,
    'commission': {'SaleCommission'},
    'adjustments': {'Compensation','ItemCompensation','CorrectionCommission','RealizationReportCorrection','AnalyticsCorrection'},
    'penalties': {'DefectRate','DefectFineModeration','DefectFineProhibitedGoods','DefectFineCounterfeitGoods',
        'DefectFineComplaint','DefectFineErrors','DefectFineShipmentDelayRate','PenaltyFeeShipmentTimeExceeded'},
}
WB_SEPARATE = {'deliveryService':'logistics','paidStorage':'storage','paidAcceptance':'acceptance',
               'penalty':'penalties','deduction':'deductions','additionalPayment':'additional_payment'}
WB_DISCLOSURES = ('rebillLogisticCost','installmentCofinancingAmount','cashbackAmount',
                 'cashbackDiscount','cashbackCommissionChange','paymentSchedule')


def number(value):
    if value is None or isinstance(value, bool):
        raise ValueError('Missing/invalid money; null is not zero')
    return _number(str(value),'money',signed=True)


def money(value):
    if not isinstance(value, dict) or value.get('currency') != 'RUB':
        raise ValueError('Expected explicit RUB amount')
    return number(value.get('amount'))


def entry(category, value, sku, source):
    return dict(category=category,signed_amount=str(value),sku=str(sku) if sku not in (None,0,'0','') else None,
                source_field=source)


def normalize_ozon(rows, types):
    result, seen = [], set()
    for row in rows:
        if type(row.get('accrual_id')) not in (int,str):
            raise ValueError('Invalid accrual identity')
        identifier=str(row['accrual_id'])
        if not identifier or identifier in seen:
            raise ValueError('Missing or duplicate accrual identity')
        seen.add(identifier)
        total=money(row['total_amount']); entries=[]; issues=[]
        def schema(value, allowed, path):
            issues.extend('unknown_branch:'+path+'.'+k for k in value.keys()-set(allowed))
        def add(category, value, sku, source):
            if value: entries.append(entry(category,value,sku,source))
        def fee(value, sku, source):
            schema(value,('type_id','accrued'),source)
            name=types.get(value['type_id'])
            category=next((k for k,v in OZON_GROUPS.items() if name in v),'other_services' if name else 'unclassified')
            if name is None: issues.append('unknown_type:'+str(value['type_id']))
            add(category,money(value['accrued']),sku,source+':'+str(name or value['type_id']))
        posting=row.get('posting') or {}
        schema(posting,('products','delivery_schema'),'posting')
        for index, product in enumerate(posting.get('products',[])):
            sku=product['sku']; prefix=f'posting.products[{index}]'
            schema(product,('sku','quantity','commission','delivery'),prefix)
            commission=product.get('commission')
            if commission is not None:
                schema(commission,('sale_amount','sale_price','seller_price','bonus','coinvestment',
                                   'sale_commission','commission','commission_ratio'),prefix+'.commission')
                add('sales',money(commission['sale_amount']),sku,prefix+'.commission.sale_amount')
                # Native effective commission can differ from the nominal sale_commission.
                add('commission',money(commission.get('commission',commission['sale_commission'])),sku,prefix+'.commission.commission')
            delivery=product.get('delivery')
            if delivery is not None:
                schema(delivery,('services','total_accrued'),prefix+'.delivery')
                previous=sum((number(e['signed_amount']) for e in entries),ZERO)
                for service in delivery['services']: fee(service,sku,prefix+'.delivery.services')
                delta=money(delivery['total_accrued'])-(sum((number(e['signed_amount']) for e in entries),ZERO)-previous)
                if delta:
                    issues.append('delivery_components_mismatch')
                    add('unexplained',delta,sku,prefix+'.delivery.residual')
        item_fees=row.get('item_fees') or {}
        schema(item_fees,('fees',),'item_fees')
        for index, product in enumerate(item_fees.get('fees',[])):
            schema(product,('sku','quantity','fees'),'item_fees.fees')
            for value in product['fees']: fee(value,product['sku'],f'item_fees.fees[{index}]')
        if row.get('non_item_fee') is not None: fee(row['non_item_fee'],None,'non_item_fee')
        # Container scope is not a SKU. Preserve the anchor via a residual until schema is verified.
        if row.get('container_fees') is not None: issues.append('container_schema_unverified')
        known={'accrual_id','date','total_amount','unit_number','accrued_category','posting','item_fees','non_item_fee','container_fees'}
        issues.extend('unknown_branch:'+k for k in row.keys()-known)
        residual=total-sum((number(e['signed_amount']) for e in entries),ZERO)
        if residual:
            add('unexplained',residual,None,'total_amount.minus_components')
            issues.append('operation_components_mismatch')
        result.append(dict(operation_id=identifier,date=row['date'][:10],source_total=str(total),
            entries=entries,issues=issues,breakdown_complete=not issues,provisional=False))
    return result


def normalize_wb(rows):
    result, seen = [], set()
    for row in rows:
        if row['currency']!='RUB': raise ValueError('Expected RUB')
        identifier=f"{row['reportId']}:{row['reportType']}:{row['rrdId']}"
        if identifier in seen: raise ValueError('Duplicate WB financial row')
        seen.add(identifier)
        sku=row.get('nmId'); entries=[]; issues=[]
        payment=number(row.get('forPay'))
        if row['docTypeName']=='Возврат': payment=-abs(payment)
        sales_operation=row['sellerOperName'] in ('Продажа','Возврат')
        if sales_operation:
            sign=-1 if row['docTypeName']=='Возврат' else 1
            revenue=number(row['retailAmount'])*sign
            acquiring=number(row['acquiringFee'])*sign
            # Effective commission including VAT/discount effects is the exact settlement bridge.
            # ppvzSalesCommission is not the final inclusive amount and must not be subtracted again.
            for category,value,source in (
                ('sales',revenue,'retailAmount'),('commission',payment-revenue+acquiring,
                 'forPay - signed(retailAmount) + signed(acquiringFee)'),
                ('acquiring',-acquiring,'acquiringFee')):
                if value: entries.append(entry(category,value,sku,source))
        elif row['sellerOperName']=='Корректировка эквайринга':
            acquiring=number(row['acquiringFee'])
            if payment!=-acquiring:issues.append('acquiring_adjustment_mismatch')
            if payment:entries.append(entry('acquiring',payment,sku,'forPay/acquiringFee'))
        elif payment:
            if row['sellerOperName'] not in {'Добровольная компенсация при возврате','Оплата брака',
                'Оплата потерянного товара','Частичная компенсация брака','Компенсация ущерба'}:
                issues.append('unknown_WB_payment_operation:'+row['sellerOperName'])
            entries.append(entry('adjustments',payment,sku,'forPay:'+row['sellerOperName']))
        for field,category in WB_SEPARATE.items():
            value=number(row.get(field))
            if value: entries.append(entry(category,value if field=='additionalPayment' else -value,sku,field))
        unverified={field:str(number(row.get(field))) for field in WB_DISCLOSURES if number(row.get(field))}
        # These are source disclosures, not extra ledger deductions. Report control verifies net effect.
        diagnostics={field:str(number(row.get(field))) for field in ('retailAmount','acquiringFee','ppvzSalesCommission')}
        result.append(dict(operation_id=identifier,date=row['rrDate'][:10],article=row.get('vendorCode',''),
            source_operation=row['sellerOperName'],entries=entries,source_total=None,
            diagnostics=diagnostics,embedded_disclosures=unverified,issues=issues,
            breakdown_complete=not issues,provisional=True))
    return result


def summarize_ledger(operations):
    categories={}; skus={}; unallocated=dict(signed_amount=ZERO,by_category={})
    total=ZERO; all_complete=True; provisional=False
    diagnostics={};unverified={};issues={};source_verified=True
    for op in operations:
        subtotal=ZERO
        all_complete &= op['breakdown_complete']
        provisional |= op['provisional']
        source_verified &= op['source_total'] is not None
        for name in op['issues']:issues[name]=issues.get(name,0)+1
        for field,value in op.get('diagnostics',{}).items():
            diagnostics[field]=diagnostics.get(field,ZERO)+number(value)
        for field,value in op.get('embedded_disclosures',{}).items():
            unverified[field]=unverified.get(field,ZERO)+number(value)
        for item in op['entries']:
            amount=number(item['signed_amount']); subtotal+=amount
            key=item['category']; categories[key]=categories.get(key,ZERO)+amount
            target=unallocated if item['sku'] is None else skus.setdefault(item['sku'],dict(signed_amount=ZERO,by_category={}))
            target['signed_amount']+=amount
            target['by_category'][key]=target['by_category'].get(key,ZERO)+amount
        if op['source_total'] is not None and subtotal!=number(op['source_total']):
            raise ValueError('Source operation conservation failed')
        total+=subtotal
    if sum((value['signed_amount'] for value in skus.values()),ZERO)+unallocated['signed_amount']!=total:
        raise ValueError('SKU plus shared conservation failed')
    def serial(value):
        return {key:serial(v) if isinstance(v,dict) else str(v) for key,v in value.items()}
    return dict(signed_operations_total=str(total),by_category=serial(categories),
        by_sku=serial(skus),unallocated=serial(unallocated),operation_count=len(operations),
        breakdown_complete=bool(all_complete),provisional=bool(provisional),
        final_marketplace_total=None,independent_reconciliation='not_performed',
        source_conservation_verified=True if source_verified else None,
        source_fields_raw_sum=serial(diagnostics),embedded_disclosures_raw_sum=serial(unverified),issues=issues,
        conservation_verified=True,profit=None,
        warning='Net marketplace accruals are not profit or a confirmed bank transfer. Effective WB commission uses retailAmount as revenue basis; ppvzSalesCommission, rebilled logistics and loyalty disclosures are not extra deductions. Advertising statistics must not be added again.')
