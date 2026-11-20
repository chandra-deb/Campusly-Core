import json
from pathlib import Path
import shutil

import pytest

from docs.experiments.m3.analyze import audit


def test_raw_correlations_and_mismatched_denominator(tmp_path):
    sample = Path(__file__).resolve().parents[2] / "docs/experiments/m2-recorder-check"
    copy = tmp_path / "b1-r1/sample"
    shutil.copytree(sample, copy)
    result = audit(copy, root=tmp_path)
    assert result["history_verified"] == result["writes"] == 2
    assert result["expected"] == result["delivered"] == 4
    summary_file = copy / "summary.json"
    summary = json.loads(summary_file.read_text())
    summary_file.write_text(json.dumps(dict(summary, expected=5)))
    with pytest.raises(ValueError, match="raw expected"):
        audit(copy, root=tmp_path)


def test_redis_restart_requires_the_lab_service_and_published_port(monkeypatch):
    from docs.experiments.m3 import faults

    container = {"Config":{"Labels":{"com.docker.compose.project":"cams-m2-synthetic",
                                     "com.docker.compose.service":"chat-redis"}},
                 "NetworkSettings":{"Ports":{"6379/tcp":[{"HostIp":"127.0.0.1","HostPort":"49123"}]}}}
    monkeypatch.setenv("LAB_REDIS_CONTAINER","synthetic")
    monkeypatch.setenv("REDIS_URL","redis://127.0.0.1:49123")
    monkeypatch.setattr(faults.subprocess,"check_output",lambda *a, **kw: json.dumps([container]))
    assert faults.redis_command()[1] == "synthetic"
    monkeypatch.setenv("REDIS_URL","redis://127.0.0.1:49124")
    with pytest.raises(RuntimeError,match="does not belong"):
        faults.redis_command()


def test_comparison_requires_an_identical_seed_and_condition():
    from docs.experiments.m3.analyze import paired

    b0 = dict(connections=50, rooms=1, rate=5, bytes=128, repetition=1, seed=17,
              topology="b0", api_p95_ms=15, fanout_p95_ms=2, cpu_cores=1, rss_mib=200, live_delivery=1)
    b1 = dict(b0, topology="b1", fanout_p95_ms=-1)
    assert paired([b0,b1])[0]["fanout_p95_ms_b1_minus_b0"] == -3
    assert paired([b0,dict(b1,seed=18)]) == []
