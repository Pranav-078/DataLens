from __future__ import annotations

import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from evaluation import relationship_accuracy


def test_accuracy_cli_writes_parseable_json_with_trailing_newline(tmp_path, monkeypatch, capsys):
    output_path = tmp_path / "relationship-accuracy.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "relationship_accuracy.py",
            "--dataset-dir",
            str(REPOSITORY_ROOT / "fixtures" / "data" / "v1_clean"),
            "--output",
            str(output_path),
        ],
    )

    assert relationship_accuracy.main() == 0

    raw = output_path.read_text(encoding="utf-8")
    assert raw.endswith("\n")
    report = json.loads(raw)
    assert report["true_positives"] == report["expected_count"]
    assert report["false_positives"] == 0
    assert report["false_negatives"] == 0
    assert report["many_to_many_metrics"]["f1"] == 1.0
    assert capsys.readouterr().out
