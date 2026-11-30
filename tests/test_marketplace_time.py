from datetime import datetime,timezone
import pytest
from readonly_mcp.marketplace_time import parse_timestamp


@pytest.mark.parametrize('fraction',['1','12','123','1234','12345','123456','123456789'])
def test_api_timestamp_fraction_lengths_are_supported_on_python310(fraction):
 stamp=parse_timestamp('2026-11-22T20:59:59.'+fraction+'Z')
 assert stamp.tzinfo is not None
 assert stamp.microsecond==int(fraction[:6].ljust(6,'0'))


def test_timestamp_requires_explicit_time_zone():
 with pytest.raises(ValueError):parse_timestamp('2026-11-22T20:59:59.12345')
