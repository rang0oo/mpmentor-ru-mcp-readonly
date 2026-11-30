"""Locate WB source hierarchy differences without accepting a rounding tolerance."""
from decimal import Decimal
from readonly_mcp.expense_ledger import number

ZERO=Decimal(0)
CENT=Decimal('0.01')


def hierarchy(campaign):
    nodes=[];dates=set()
    def compare(level,parent,children,**identity):
        declared=None if parent.get('sum') is None else number(parent['sum'])
        values=[None if c.get('sum') is None else number(c['sum']) for c in children]
        total=sum(values,ZERO) if all(v is not None for v in values) else None
        delta=declared-total if declared is not None and total is not None else None
        bound=Decimal(len(children)+1)*CENT/2
        cents=declared is not None and declared==declared.quantize(CENT) and all(v is not None and v==v.quantize(CENT) for v in values)
        status=('unavailable' if delta is None else 'exact' if not delta else
            'rounding_compatible_unconfirmed' if cents and abs(delta)<=bound else 'difference_requires_review')
        nodes.append(dict(parent_level=level,**identity,declared_rub=str(declared) if declared is not None else None,
            children_sum_rub=str(total) if total is not None else None,difference_rub=str(delta) if delta is not None else None,
            children_count=len(children),rounding_bound_rub=str(bound),status=status,cause_confirmed=False))
    compare('campaign',campaign,campaign['days'])
    for day in campaign['days']:
        stamp=day['date'][:10]
        if stamp in dates:raise ValueError('Duplicate WB campaign day')
        dates.add(stamp);platforms=set()
        compare('day',day,day['apps'],date=stamp)
        for app in day['apps']:
            if app['appType'] in platforms:raise ValueError('Duplicate WB platform in campaign day')
            platforms.add(app['appType'])
            compare('platform',app,app['nms'],date=stamp,platform=app['appType'])
    differences=[n for n in nodes if n['difference_rub'] is not None and number(n['difference_rub'])!=0]
    return dict(hierarchy_complete=all(n['status']!='unavailable' for n in nodes),
        difference_count=len(differences),requires_review_count=sum(n['status']=='difference_requires_review' for n in differences),
        rounding_compatible_count=sum(n['status']=='rounding_compatible_unconfirmed' for n in differences),
        nodes=nodes,warning='Совместимость с независимым округлением до копейки — гипотеза, не подтверждённая причина и не разрешение списать остаток.')
