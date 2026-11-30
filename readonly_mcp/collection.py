"""Bounded, foreground-only collections with durable read checkpoints."""
import asyncio
import copy
import hashlib
import math
from contextvars import ContextVar
from time import monotonic,time
from uuid import uuid4
from readonly_mcp.business_store import BusinessStore,encoded

CALL_BUDGET=120
REQUEST_RESERVE=48
RUN_LIFETIME=4*60*60
_CURRENT=ContextVar('marketplace_collection',default=None)


class CollectionScopeChanged(ValueError):
    pass


class CollectionPaused(Exception):
    def __init__(self,retry_after=1):
        self.retry_after=max(1,math.ceil(retry_after))


def current():return _CURRENT.get()


def ensure_budget(seconds=REQUEST_RESERVE):
    task=current()
    if task is not None:
        task.guard()
        if task.deadline-monotonic()<=seconds:raise CollectionPaused()


def set_phase(name):
    task=current()
    if task is not None:
        task.run['phase']=name;task.delay_index=0;task.save()


def metadata():
    task=current()
    return task.metadata() if task else None


async def read(key,fetch,*,cache=True,before_fetch=None):
    """Cache only a completed source read; fresh polling/submissions use cache=False."""
    task=current()
    if task is None:
        if before_fetch is not None:await before_fetch()
        return await fetch()
    ensure_budget(0)
    digest=hashlib.sha256(encoded(dict(phase=task.run['phase'],request=key)).encode()).hexdigest()
    if cache and digest in task.run['reads']:
        saved=task.store.snapshot_by_id(task.run['reads'][digest],task.read_context)
        if saved is None or saved['payload']['run_id']!=task.run['id']:
            raise ValueError('Collection source reference is unavailable or outside this run')
        task.reused+=1
        return copy.deepcopy(saved['payload']['value'])
    if before_fetch is not None:await before_fetch()
    ensure_budget()
    value=await asyncio.wait_for(fetch(),timeout=45)
    task.guard()
    stamp=time()
    task.run.setdefault('source_observed_from',stamp);task.run['source_observed_to']=stamp
    if cache:
        identifier=task.store.save_snapshot(task.read_context,dict(run_id=task.run['id'],value=value,
            request_digest=digest,observed_at=stamp),complete=True)
        task.run['reads'][digest]=identifier
        task.save()
    return copy.deepcopy(value)


async def sleep(seconds):
    task=current()
    if task is None:return await asyncio.sleep(seconds)
    ensure_budget(0)
    key=f"{task.run['phase']}:{task.delay_index}";task.delay_index+=1
    if key not in task.run['waits']:
        task.run['waits'][key]=time()+seconds;task.save()
    remaining=max(0,task.run['waits'][key]-time())
    if remaining>=task.deadline-monotonic():raise CollectionPaused(remaining)
    if remaining:await asyncio.sleep(remaining)


class Collection:
    def __init__(self,store,context,run,guard):
        self.store=store;self.context=context;self.run=run;self.guard=guard
        self.read_context={**context,'dataset':'collection_read_v1'}
        self.deadline=monotonic()+CALL_BUDGET;self.delay_index=0;self.reused=0

    def save(self):
        self.guard();self.store.save_snapshot(self.context,self.run,complete=True)

    def metadata(self):
        return dict(run_id=self.run['id'],started_at_epoch=self.run['started_at'],
            source_observed_from_epoch=self.run.get('source_observed_from'),
            source_observed_to_epoch=self.run.get('source_observed_to'),
            completed_reads=len(self.run['reads']),reused_reads_this_call=self.reused,
            collection_mode='on_demand_only')

    def pending(self,retry_after=1,reason='call_budget'):
        self.save()
        return dict(status='in_progress',context=self.run['report_context'],run_id=self.run['id'],
            retry_after=max(1,math.ceil(retry_after)),reason=reason,
            progress=dict(phase=self.run['phase'],completed_reads=len(self.run['reads'])),
            message='Часть данных сохранена. Повторите тот же refresh после retry_after; без нового запроса сбор не продолжается.')


async def run_collection(context,options,work,guard,*,store=None):
    """Nested reports share the caller's budget, lease and immutable source cache."""
    if current() is not None:return await work()
    try:guard()
    except CollectionScopeChanged:
        return dict(status='unavailable',context=context,reason='cabinet_changed')
    store=store or BusinessStore();run_context={**context,'dataset':'collection_run_v1'}
    owner=uuid4().hex;lock_key=encoded(dict(path=str(store.path.resolve()),market=context['market'],cabinet=context['cabinet']))
    with store.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS collection_leases (scope TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL)')
        acquired=db.execute('INSERT INTO collection_leases VALUES(?,?,?) ON CONFLICT(scope) DO UPDATE SET owner=excluded.owner,expires=excluded.expires WHERE collection_leases.expires<=?',
            (lock_key,owner,time()+CALL_BUDGET+60,time())).rowcount
    if not acquired:
        return dict(status='in_progress',context=context,retry_after=10,reason='collection_already_running',
            message='Для этого кабинета и периода уже выполняется запрос. Новая выгрузка не запущена.')
    token=None
    try:
        saved=store.latest_snapshot(run_context);run=saved['payload'] if saved else {}
        if not (run.get('active') and run.get('options')==options and time()-run['started_at']<RUN_LIFETIME):
            run=dict(id=uuid4().hex,started_at=time(),active=True,options=options,report_context=context,
                phase='starting',reads={},waits={})
        task=Collection(store,run_context,run,guard);task.save();token=_CURRENT.set(task)
        try:
            result=await asyncio.wait_for(work(),timeout=CALL_BUDGET)
        except CollectionPaused as pause:return task.pending(pause.retry_after)
        except asyncio.TimeoutError:return task.pending(reason='call_deadline')
        if result.get('status') not in ('in_progress','unavailable','source_unavailable'):
            run['active']=False
            if type(result.get('snapshot_id')) is int and result['snapshot_id']>0:run['result_snapshot_id']=result['snapshot_id']
        task.save()
        if result.get('status')=='in_progress':
            result={**result,'run_id':run['id'],'progress':dict(phase=run['phase'],completed_reads=len(run['reads']))}
        return {**result,'collection':task.metadata()}
    except CollectionScopeChanged:
        return dict(status='unavailable',context=context,reason='cabinet_changed')
    finally:
        if token is not None:_CURRENT.reset(token)
        with store.connection() as db:db.execute('DELETE FROM collection_leases WHERE scope=? AND owner=?',(lock_key,owner))
