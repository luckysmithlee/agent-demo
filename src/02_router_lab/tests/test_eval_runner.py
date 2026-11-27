import json

import pytest

from router_lab.eval_runner import (
    DEFAULT_DATASETS,
    DatasetError,
    GateThresholds,
    check_gate,
    load_rows,
    main,
    run_eval,
    run_suite,
)


def write_jsonl(path, rows):
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def test_default_datasets_are_disjoint_and_cover_all_labels():
    reports = run_suite(DEFAULT_DATASETS)["reports"]

    assert len(reports) == 2
    for report in reports:
        assert set(report["label_counts"]) == {"chat", "research", "coding"}
        assert report["correct"] + len(report["misclassifications"]) == report["total"]


def test_report_has_layered_metrics():
    report = run_eval(DEFAULT_DATASETS[0])

    assert set(report["confusion_matrix"]) == {"chat", "research", "coding"}
    assert set(report["per_class"]) == {"chat", "research", "coding"}
    for label, metrics in report["per_class"].items():
        assert 0.0 <= metrics["precision"] <= 1.0
        assert 0.0 <= metrics["recall"] <= 1.0
        assert 0.0 <= metrics["f1"] <= 1.0
        assert metrics["support"] == report["label_counts"][label]

    bucket_counts = sum(
        bucket["count"] for bucket in report["confidence_buckets"].values()
    )
    assert bucket_counts == report["total"]


def test_confusion_matrix_totals_match_dataset():
    report = run_eval(DEFAULT_DATASETS[0])
    matrix_total = sum(
        count
        for row in report["confusion_matrix"].values()
        for count in row.values()
    )

    assert matrix_total == report["total"]


def test_false_tool_rate_uses_chat_denominator(tmp_path):
    dataset = write_jsonl(
        tmp_path / "small.jsonl",
        [
            {"request": "修复这个 bug", "expected_task": "chat"},
            {"request": "修复这个 bug", "expected_task": "coding"},
        ],
    )

    with pytest.raises(DatasetError, match="duplicate"):
        load_rows(dataset)

    dataset = write_jsonl(
        tmp_path / "small.jsonl",
        [
            {"request": "修复这个 bug", "expected_task": "chat"},
            {"request": "实现新的接口", "expected_task": "coding"},
        ],
    )
    report = run_eval(dataset)

    assert report["chat_support"] == 1
    assert report["false_tool_count"] == 1
    assert report["false_tool_rate"] == 1.0
    assert report["misclassifications"] == [
        {
            "sample_index": 1,
            "expected_task": "chat",
            "predicted_task": "coding",
            "matched_keywords": ["修复", "bug"],
        }
    ]


@pytest.mark.parametrize(
    "rows",
    [
        [{"request": "解释 TCP", "expected_task": "unknown"}],
        [{"request": "解释 TCP"}],
        [{"request": "", "expected_task": "chat"}],
        [{"request": "解释 TCP", "expected_task": "chat", "extra": 1}],
        [],
    ],
)
def test_dataset_validation_rejects_bad_rows(tmp_path, rows):
    dataset = write_jsonl(tmp_path / "bad.jsonl", rows)

    with pytest.raises(DatasetError):
        load_rows(dataset)


def test_dataset_validation_rejects_bad_json(tmp_path):
    dataset = tmp_path / "bad.jsonl"
    dataset.write_text("{not json}\n", encoding="utf-8")

    with pytest.raises(DatasetError, match="invalid JSON"):
        load_rows(dataset)


def test_gate_reports_each_violation():
    report = {
        "dataset": "x.jsonl",
        "route_accuracy": 0.5,
        "false_tool_rate": 0.5,
        "latency_ms": {"p95": 100.0},
    }
    violations = check_gate(report, GateThresholds())

    assert len(violations) == 3


def test_gate_thresholds_validate_ranges():
    with pytest.raises(ValueError):
        GateThresholds(min_accuracy=1.5)
    with pytest.raises(ValueError):
        GateThresholds(max_p95_latency_ms=0)


def test_cli_reports_holdout_gate_result(capsys):
    exit_code = main([str(DEFAULT_DATASETS[1])])

    output = json.loads(capsys.readouterr().out)
    violations = check_gate(output["reports"][0], GateThresholds())
    assert exit_code == int(bool(violations))
    assert output["gate"]["passed"] is (not violations)
    assert output["gate"]["violations"] == violations


def test_cli_passes_on_unambiguous_fixture(tmp_path, capsys):
    dataset = write_jsonl(
        tmp_path / "clean.jsonl", [{"request": "解释 TCP", "expected_task": "chat"}]
    )

    exit_code = main([str(dataset), "--max-p95-ms", "1000"])

    output = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert output["gate"]["passed"] is True


def test_cli_fails_on_false_tool_grant(tmp_path, capsys):
    dataset = write_jsonl(
        tmp_path / "wrong.jsonl", [{"request": "修复这个 bug", "expected_task": "chat"}]
    )

    exit_code = main([str(dataset), "--max-p95-ms", "1000"])

    output = json.loads(capsys.readouterr().out)
    assert exit_code == 1
    assert output["gate"]["passed"] is False
    assert any("false_tool_rate" in item for item in output["gate"]["violations"])


def test_cli_rejects_normalized_overlap_between_splits(tmp_path, capsys):
    dev = write_jsonl(
        tmp_path / "dev.jsonl", [{"request": "解释 ＲＡＧ   基础", "expected_task": "chat"}]
    )
    holdout = write_jsonl(
        tmp_path / "holdout.jsonl", [{"request": "解释 rag 基础", "expected_task": "chat"}]
    )

    assert main([str(dev), str(holdout)]) == 2
    assert "holdout.jsonl: sample 1 overlaps with dev.jsonl" in capsys.readouterr().err
