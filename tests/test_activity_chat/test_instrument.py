import pytest
from scripts.m2.instrument import percentiles, trial


def test_percentiles_keep_signed_delivery_times():
    assert percentiles([-2, 1, 2, 3]) == {"p50": 1, "p95": 3, "p99": 3}
    assert percentiles([])["p95"] is None


async def test_existing_raw_directory_is_preserved(tmp_path):
    with pytest.raises(FileExistsError):
        await trial({}, tmp_path)
