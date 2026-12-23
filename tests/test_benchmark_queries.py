"""不同批次的教务快照不可混作同一组历史基准。"""

import json

import pytest

from scripts import benchmark_queries as bench


@pytest.fixture
def snapshot():
    path = bench.ROOT / "examples" / "catalog-2026-fall.sample.json"
    data = json.loads(path.read_bytes())
    for i, row in enumerate(data["sections"], start=1):
        row["ustc_lesson_id"] = i
    return data


def test_current_accepts_new_count_and_baseline_checks_content(snapshot):
    row = snapshot["sections"][0]
    snapshot["sections"] = [
        dict(row, section_id=f"test.{i}", section_no=str(i), ustc_lesson_id=i)
        for i in range(1, 2884)
    ]
    assert len(bench.check_snapshot(snapshot)) == 64
    with pytest.raises(ValueError, match="历史基准"):
        bench.check_snapshot(snapshot, "baseline")
    snapshot["sections"].pop()
    with pytest.raises(ValueError, match="摘要"):
        bench.check_snapshot(snapshot, "baseline")


def test_baseline_matches_published_record(snapshot, monkeypatch):
    record = (bench.ROOT / "docs/query-plans.txt").read_text(encoding="utf-8")
    assert f"sections_sha256 {bench.BASELINE_SHA256}\n" in record
    assert f"'sections': {bench.BASELINE_COUNT}," in record
    digest = bench.check_snapshot(snapshot)
    monkeypatch.setattr(bench, "BASELINE_COUNT", len(snapshot["sections"]))
    monkeypatch.setattr(bench, "BASELINE_SHA256", digest)
    assert bench.check_snapshot(snapshot, "baseline") == digest
    snapshot["sections"][0]["course_name"] += "（更名）"
    with pytest.raises(ValueError, match="摘要"):
        bench.check_snapshot(snapshot, "baseline")


@pytest.mark.parametrize("invalid_id", [None, True, 0, "1", 2])
def test_current_rejects_invalid_or_duplicate_lesson_ids(snapshot, invalid_id):
    snapshot["sections"][0]["ustc_lesson_id"] = invalid_id
    with pytest.raises(ValueError, match="教务 ID"):
        bench.check_snapshot(snapshot)


def test_current_requires_same_source_semester_and_nonempty_data(snapshot):
    for change in (
        {"source": {**snapshot["source"], "url": "https://example.org"}},
        {"semester": {**snapshot["semester"], "code": "2027-Spring"}},
        {"sections": []},
    ):
        with pytest.raises(ValueError):
            bench.check_snapshot({**snapshot, **change})


def test_baseline_rejected_before_database_access(snapshot, tmp_path, monkeypatch, capsys):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    output = tmp_path / "report.json"
    monkeypatch.setattr(bench, "connect_db", lambda: pytest.fail("无效输入不应连接数据库"))
    monkeypatch.setattr(bench.sys, "argv", [
        "benchmark_queries.py", str(path), "--mode", "baseline", "--out", str(output),
    ])
    with pytest.raises(SystemExit) as error:
        bench.main()
    assert error.value.code == 2
    assert "--mode current" in capsys.readouterr().err
    assert not output.exists()
