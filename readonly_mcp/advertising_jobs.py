"""Ozon report checkpoints. Reuse UUIDs; never silently create replacement jobs."""
from readonly_mcp import collection
import asyncio
from decimal import Decimal
from uuid import UUID
from readonly_mcp.ozon_advertising import get_ozon_advertising_details,submit_report,ReportRateLimited


def make_plan(controls,inventory):
    indexed={row['id']:row for row in inventory}
    if len(indexed)!=len(inventory):raise ValueError('Duplicate Ozon campaign identity')
    plan=[]
    for identifier,value in controls.items():
        if not Decimal(value):continue
        row=indexed.get(identifier)
        if not row:continue  # preserved as unmapped control, never assumed zero
        kind=None
        if row['advObjectType']=='SKU' and row['PaymentType']=='CPC':kind='cpc'
        elif row['advObjectType']=='SEARCH_PROMO':kind='cpo_selected'
        elif row['advObjectType']=='ALL_SKU_PROMO':kind='cpo_all_orders'
        if kind:
            if kind!='cpc' and sum(r['advObjectType']==row['advObjectType'] and
                    bool(Decimal(controls.get(r['id'],'0'))) for r in inventory)!=1:
                continue  # aggregate instrument cannot be guessed onto multiple campaigns
            plan.append(dict(kind=kind,campaign_id=identifier))
    return plan


async def advance_jobs(plan,start,end,save,*,budget=3):
    processed=0
    for job in plan:
        if job.get('result') is not None:continue
        if processed>=budget:break
        if not job.get('report_id'):
            if job.get('submission_state') in ('submitting','uncertain'):
                raise ValueError('Report submission uncertain; inspect existing Ozon reports before retrying')
            collection.ensure_budget(50)
            job['submission_state']='submitting';save()
            try:
                job['report_id']=await asyncio.wait_for(submit_report(job['kind'],start,end,
                    job['campaign_id'] if job['kind']=='cpc' else None),timeout=45)
            except collection.CollectionPaused:
                job['submission_state']='not_submitted';save()
                raise
            except ReportRateLimited:
                job['submission_state']='not_submitted';save()
                raise
            except Exception:
                job['submission_state']='uncertain';save()
                raise
            job['submission_state']='submitted';save()
        kwargs={'campaign_id':job['campaign_id']} if job['kind']=='cpc' else {}
        if job.get('report_id'):kwargs['report_id']=UUID(job['report_id'])
        result=await asyncio.wait_for(get_ozon_advertising_details(job['kind'],start,end,**kwargs),timeout=45)
        processed+=1
        if result.get('report_id'):job['report_id']=result['report_id']
        if result['status']=='ok':job['result']=result
        elif result['status']!='in_progress':
            job['error']='upstream_report_failed'
            save()
            raise ValueError('Ozon advertising report failed; existing UUID retained')
        save()
        if result['status']=='in_progress':return False
    return all(job.get('result') is not None for job in plan)


def to_fragment(job):
    result=job['result']
    if job['kind']=='cpo_selected':
        rows=[{**r,'expense_rub':str(Decimal(r['combo_expense_rub'])+Decimal(r['cpo_expense_rub']))}
              for r in result['products']]
        expense=str(sum((Decimal(r['expense_rub']) for r in rows),Decimal(0)))
    else:
        rows=result['products'];expense=result['expense_rub']
    return dict(campaign_id=job['campaign_id'],scope=job['kind'],expense_rub=expense,
                products=rows,days=result.get('days',[]),report_id=job.get('report_id'),
                component_difference_rub=result.get('component_difference_rub'))


def shared_fragments(task):
    """Confirmed campaign costs with no verified historical SKU breakdown."""
    kinds={'REF_VK','REF_BLOGGER','BANNER'}
    indexed={r['id']:r for r in task['inventory']}
    result=[]
    for identifier,value in task['controls'].items():
        row=indexed.get(identifier)
        if row is not None and row['advObjectType'] in kinds:
            result.append(dict(campaign_id=identifier,scope='ozon_'+row['advObjectType'].lower(),
                expense_rub=value,products=[],shared_scope=True,
                warning='Expense confirmed by campaign control. No historical SKU breakdown verified.'))
    return result
