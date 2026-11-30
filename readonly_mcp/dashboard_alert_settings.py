"""Cabinet-scoped, immutable alert settings; never shared across installations."""
from readonly_mcp.dashboard_alerts import AlertThresholds


def context(market,cabinet):
    return dict(market=market,cabinet=cabinet,dataset='dashboard_alert_rules_v1',
        date_from='1970-01-01',date_to='1970-01-01',date_basis='configuration_version',currency='RUB')


def load_thresholds(store,market,cabinet):
    saved=store.latest_snapshot(context(market,cabinet))
    return AlertThresholds.model_validate(saved['payload']['thresholds']) if saved else AlertThresholds(),saved['id'] if saved else None


def save_thresholds(store,market,cabinet,values):
    current,_=load_thresholds(store,market,cabinet)
    merged=AlertThresholds.model_validate({**current.model_dump(),**values.model_dump(exclude_unset=True)})
    return store.save_snapshot(context(market,cabinet),dict(thresholds=merged.model_dump(mode='json'),
        source='user_confirmed_chat_or_dashboard',policy_version='product_alerts_v1'),complete=True)
