"""双机对拍核心算法测试（不依赖数据库与 Redis）。"""
import pytest

from src.business.clock_sync import (
    MIN_REFERENCE_PAIRS, SyncError, half_beat_seconds, paired_rows, sync_scene,
)
from src.business.demo import CLOCK_OFFSET, CLOCK_RATE, TEMPO_BPM, demo_stamp_rows
from src.business.scene_pipeline import process_scene


def _scenes():
    grouped = {}
    for row in demo_stamp_rows():
        grouped.setdefault(row["scene_id"], []).append(row)
    return grouped


def test_demo_rows_are_out_of_order_and_group_by_scene():
    scenes = _scenes()
    assert set(scenes) == {"SC-01", "SC-02"}
    for rows in scenes.values():
        clocks = [row["clock_seconds"] for row in rows if row["source"] == "board"]
        assert clocks != sorted(clocks), "演示数据应模拟乱序到达"
        assert {row["source"] for row in rows} == {"board", "pad"}


def test_half_beat():
    assert half_beat_seconds(TEMPO_BPM) == pytest.approx(0.25)


def test_sync_recovers_clock_rate_and_offset():
    rows = _scenes()["SC-01"]
    half_beat, fits, pending = sync_scene(rows)
    assert half_beat == pytest.approx(0.25)
    assert len(pending) == 6
    for name, fit in fits.items():
        assert fit.valid, fit.reason
        if name == "median_offset":
            assert fit.rate == 1.0
        else:
            assert fit.rate == pytest.approx(CLOCK_RATE, abs=2e-3)
        assert fit.offset == pytest.approx(CLOCK_OFFSET, abs=3e-2)
        assert fit.ref_max_residual <= half_beat
        assert fit.holdout_max_residual <= half_beat
        assert len(fit.pairs) >= MIN_REFERENCE_PAIRS
        assert fit.holdout_pairs, "留出跺脚必须完成独立验收"


def test_holdout_never_used_for_fitting():
    rows = _scenes()["SC-01"]
    half_beat, fits, _ = sync_scene(rows)
    fit = fits["theil_sen"]
    paired_board_ids = {board["beat_no"] for board, _, _ in fit.pairs}
    holdout_ids = {row["beat_no"] for row in rows
                   if row["source"] == "board" and row["role"] == "holdout"}
    assert not paired_board_ids & holdout_ids


def test_paired_rows_carry_pad_references_and_board_measures():
    rows = _scenes()["SC-01"]
    _, fits, _ = sync_scene(rows)
    joined = paired_rows(fits["ols"])
    assert {row["split"] for row in joined} == {"参考", "留出"}
    for row in joined:
        assert row["left_ref"] is not None and row["right_ref"] is not None
        assert all(row[f"bridge_{n}"] is not None for n in range(1, 5))


def test_pipeline_succeeds_and_uses_board_beat_numbers():
    rows = _scenes()["SC-01"]
    result = process_scene(rows, 1.6)
    assert result["handoff_blocked"] is False
    assert result["canonical_method"] == "theil_sen"
    beats = [row["sample_id"] for row in result["rows"]]
    assert beats == sorted(beats, key=int)
    # cue 拍号必须来自舞板机
    board_pending = {str(row["beat_no"]) for row in rows
                     if row["source"] == "board" and row["role"] == "pending"}
    assert set(beats) == board_pending


def test_scene_missing_pad_is_rejected():
    rows = [row for row in _scenes()["SC-01"] if row["source"] == "board"]
    with pytest.raises(SyncError):
        sync_scene(rows)


def test_holdout_over_half_beat_blocks_every_method():
    rows = [dict(row) for row in _scenes()["SC-01"]]
    # 把留出跺脚的压力垫时钟整体错开超过半拍（0.3s > 0.25s）。
    for row in rows:
        if row["source"] == "pad" and row["role"] == "holdout":
            row["clock_seconds"] += 0.3
    _, fits, _ = sync_scene(rows)
    assert all(not fit.valid for fit in fits.values())
    assert all("留出" in (fit.reason or "") for fit in fits.values())
    with pytest.raises(SyncError):
        process_scene(rows, 1.6)


def test_clean_scene_is_not_ambiguous():
    result = process_scene(_scenes()["SC-01"], 1.6)
    assert result["ambiguous"] is False
    assert result["handoff_blocked"] is False
    assert all(card["usable"] for card in result["methods"])


def _fake_fit(method, residual):
    from src.business.clock_sync import MethodFit
    return MethodFit(method=method, rate=1.001, offset=0.04, pairs=[(1, 1, 0.01)] * 3,
                     ref_max_residual=residual, ref_rmse=residual / 2,
                     holdout_pairs=[(1, 1, residual)], holdout_max_residual=residual,
                     holdout_rmse=residual / 2)


def _outcome(decisions):
    cues = [{"sample_id": str(idx + 1), "left_force": 1.0, "right_force": 1.0,
             "peak": 1.0, "decision": decision} for idx, decision in enumerate(decisions)]
    return {"cues": cues, "mae": [0.1, 0.1], "correlation": [0.9, 0.9]}


def test_adjudicate_marks_pending_review_when_trigger_beats_diverge():
    from src.business.scene_pipeline import adjudicate
    methods = ["median_offset", "ols", "theil_sen"]
    fits = {name: _fake_fit(name, 0.1) for name in methods}
    outcomes = {
        "median_offset": _outcome(["左区触发", "静默"]),
        "ols": _outcome(["双区触发", "静默"]),
        "theil_sen": _outcome(["左区触发", "静默"]),
    }
    result = adjudicate("SC-09", 120, 0.25, 1.6, fits, outcomes, {})
    assert result["ambiguous"] is True
    assert result["handoff_blocked"] is True
    assert result["canonical_method"] == "theil_sen"
    assert result["block_reasons"] and "待核" in result["block_reasons"][0]
    # 首选对法结果仍可查看，供复核员核对分歧
    assert [row["decision"] for row in result["rows"]] == ["左区触发", "静默"]


def test_adjudicate_agreed_methods_are_handed_off():
    from src.business.scene_pipeline import adjudicate
    methods = ["median_offset", "ols", "theil_sen"]
    fits = {name: _fake_fit(name, 0.1) for name in methods}
    outcomes = {name: _outcome(["左区触发", "静默"]) for name in methods}
    result = adjudicate("SC-09", 120, 0.25, 1.6, fits, outcomes, {})
    assert result["ambiguous"] is False
    assert result["handoff_blocked"] is False


def test_adjudicate_raises_when_no_method_passes():
    from src.business.clock_sync import SyncError as _SyncError
    from src.business.scene_pipeline import adjudicate
    methods = ["median_offset", "ols", "theil_sen"]
    fits = {name: _fake_fit(name, 0.1) for name in methods}
    for fit in fits.values():
        fit.reason = "留出跺脚对拍最大误差超过半拍，不予交接。"
    with pytest.raises(_SyncError):
        adjudicate("SC-09", 120, 0.25, 1.6, fits, {},
                   {name: fit.reason for name, fit in fits.items()})


def test_reference_over_half_beat_is_reported():
    rows = [dict(row) for row in _scenes()["SC-01"]]
    for row in rows:
        if row["source"] == "pad" and row["role"] == "reference":
            row["clock_seconds"] += 0.4
    _, fits, _ = sync_scene(rows)
    assert all(not fit.valid for fit in fits.values())
