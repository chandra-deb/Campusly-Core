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
