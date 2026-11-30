"""Local orchestration state. Native component collections retain their own cabinet leases."""
import hashlib,os,tempfile
from datetime import datetime,timezone
from uuid import uuid4
from time import time
from readonly_mcp.business_store import encoded
from readonly_mcp import collection


def context(cabinets,start,end,*,dataset='business_dashboard_v1',view_options=None):
    key='dashboard:'+encoded(cabinets)
    if view_options is not None:key+=':view:'+hashlib.sha256(encoded(view_options).encode()).hexdigest()
    return dict(market=next(iter(cabinets)),cabinet=key,dataset=dataset,date_from=str(start),date_to=str(end),date_basis='see_components',currency='RUB')


def acquire(store,cabinets):
    owner=uuid4().hex
    with store.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS dashboard_leases (scope TEXT PRIMARY KEY,owner TEXT,expires REAL)')
        for market,cabinet in cabinets.items():
            key=encoded([market,cabinet])
            result=db.execute('INSERT INTO dashboard_leases VALUES(?,?,?) ON CONFLICT(scope) DO UPDATE SET owner=excluded.owner,expires=excluded.expires WHERE dashboard_leases.expires<=?',(key,owner,time()+collection.CALL_BUDGET+60,time())).rowcount
            if not result:
                db.execute('DELETE FROM dashboard_leases WHERE owner=?',(owner,));return None
    return owner


def release(store,owner):
    with store.connection() as db:db.execute('DELETE FROM dashboard_leases WHERE owner=?',(owner,))


def export_file(store,content,extension):
    folder=store.path.parent/'exports';folder.mkdir(parents=True,exist_ok=True)
    fd,path=tempfile.mkstemp(prefix='business-dashboard-',suffix='.'+extension,dir=folder)
    with os.fdopen(fd,'w',encoding='utf-8') as handle:handle.write(content)
    return path


def component_context(market,cabinet,start,end,kind):
    from readonly_mcp.profit_inputs import profit_context
    from readonly_mcp.inventory_report import report_context
    if kind=='inventory':return report_context(market,cabinet,start,end)
    return {**profit_context(market,cabinet,start,end,'full_rnp_v1'),'date_basis':'see_components'}


def summarize_component(store,result,market,cabinet,start,end,kind):
    entry={k:result[k] for k in ('status','snapshot_id','run_id','retry_after','error_stage') if k in result}
    entry.update(market=market,cabinet=cabinet,date_from=str(start),date_to=str(end),kind=kind)
    if result.get('status') not in ('saved','saved_partial','in_progress'):
        previous=store.latest_snapshot(component_context(market,cabinet,start,end,kind))
        if previous and previous['payload'].get('status') in ('saved','saved_partial'):
            entry.update(attempt_status=entry['status'],status='fallback',snapshot_id=previous['id'])
    return entry


def begin_attempt(store,market,cabinet,start,end,kind):
    ctx=component_context(market,cabinet,start,end,kind)
    saved=store.latest_snapshot({**ctx,'dataset':'collection_run_v1'})
    return dict(started_at=time(),prior_active_id=saved['payload']['id'] if saved and saved['payload'].get('active') else None)


def recovered_component(store,market,cabinet,start,end,kind,attempt,history_periods):
    ctx=component_context(market,cabinet,start,end,kind)
    saved=store.latest_snapshot({**ctx,'dataset':'collection_run_v1'})
    if not saved:return None
    run=saved['payload'];options={'history_periods':history_periods,'maturity_days':28,'refresh_components':True} if kind=='rnp' else {}
    if run.get('active') or run.get('options')!=options or run.get('report_context')!=ctx:return None
    if run.get('started_at',0)<attempt['started_at'] and run.get('id')!=attempt.get('prior_active_id'):return None
    result=store.snapshot_by_id(run.get('result_snapshot_id'),ctx)
    if not result or result['payload'].get('status') not in ('saved','saved_partial'):return None
    return dict(status=result['payload']['status'],snapshot_id=result['id'])
