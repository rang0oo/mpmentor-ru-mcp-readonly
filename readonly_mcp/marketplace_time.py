"""Explicit-zone API timestamps, including variable/nanosecond fractions on Python 3.10."""
import re
from datetime import datetime


def parse_timestamp(value):
    if not isinstance(value,str) or len(value)>128:raise ValueError('Invalid API timestamp')
    normalized=re.sub(r'(\d{2}:\d{2}:\d{2})\.(\d+)',
        lambda match:match[1]+'.'+match[2][:6].ljust(6,'0'),value)
    stamp=datetime.fromisoformat(normalized.replace('Z','+00:00'))
    if stamp.tzinfo is None:raise ValueError('API timestamp requires an explicit time zone')
    return stamp
