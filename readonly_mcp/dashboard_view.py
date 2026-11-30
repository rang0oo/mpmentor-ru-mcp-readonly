"""One safe HTML renderer for standalone exports and the embedded MCP App."""
import json
from pathlib import Path


def render_dashboard(report=None):
    payload=None if report is None else {k:report[k] for k in ('status','view','components','progress','run_id') if k in report}
    data=json.dumps(payload,ensure_ascii=False,allow_nan=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026').replace('\u2028','\\u2028').replace('\u2029','\\u2029')
    script=Path(__file__).with_name('dashboard_interactions.js').read_text()
    return Path(__file__).with_name('business_dashboard.html').read_text().replace('/*DASHBOARD_ALERT_UI*/',Path(__file__).with_name('dashboard_alerts_ui.js').read_text()).replace('/*DASHBOARD_INTERACTIONS*/',script).replace('/*DASHBOARD_REFERENCE_CSS*/',Path(__file__).with_name('dashboard_reference.css').read_text()).replace('/*DASHBOARD_REFERENCE*/',Path(__file__).with_name('dashboard_reference.js').read_text()).replace('/*DASHBOARD_ADVERTISING*/',Path(__file__).with_name('dashboard_advertising.js').read_text()).replace('/*DASHBOARD_DATA*/null',data)
