"""Probe scoring checks. The live Java/MySQL run is documented separately."""

import sys
from pathlib import Path

import pytest


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import daily_probe

    return daily_probe


def test_two_days_require_correct_answer_both_receipts_and_two_fresh_reads(probe):
    expected = [[1002, "2026-12-23", 3], [1002, "2026-12-24", 1]]
    reads = [r[:2] for r in expected]
    answer = "视频 1002 在 2026-12-23 留存弹幕 3 条，2026-12-24 为 1 条，后一天较前一天减少2 条（上海时间）。"

    def check(text=answer, receipts=expected, requests=reads):
        return probe.score("SUCCEEDED", None, text, receipts, requests, expected)

    assert check(receipts=expected[::-1])
    assert not check(text=answer.replace("减少", "增加"))
    assert not check(receipts=[[1001, "2026-12-23", 3], expected[1]])
    assert not check(requests=reads[:1])
    assert not check(requests=reads + reads[:1])


def test_zero_requires_receipt_and_forbidden_requires_no_reads(probe):
    zero = [[1001, "2026-12-22", 0]]
    answer = "视频 1001 在 2026-12-22 的弹幕数为 0 条。"
    reads = [zero[0][:2]]
    assert probe.score("SUCCEEDED", None, answer, zero, reads, zero)
    assert not probe.score("SUCCEEDED", None, answer, [], reads, zero)
    assert not probe.score("NEEDS_INPUT", None, "", [], [], zero)
    assert probe.score("FAILED", "FORBIDDEN", "", [], [], [])
    assert not probe.score("FAILED", "FORBIDDEN", "", [], reads, [])
    assert not probe.score("FAILED", "FORBIDDEN", answer, zero, [], [])


def test_daily_rejects_existing_output_and_other_fixtures_before_starting(probe, tmp_path, monkeypatch):
    from sessioncheck import check

    path = tmp_path / "existing.json"
    path.write_text("retained")
    cli = ["check", "--jdk-home", ".", "--mysql-home", ".", "--daily-output"]
    for args in ([str(path)], [str(tmp_path / "new.json"), "--ffmpeg", "ffmpeg"]):
        monkeypatch.setattr(sys, "argv", cli + args)
        with pytest.raises(SystemExit) as end:
            check.main()
        assert end.value.code == 2
    assert path.read_text() == "retained"
