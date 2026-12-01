"""双机录制 CSV 解析与口径校验测试。"""
import pytest

from src.business.demo import demo_stamp_rows
from src.business.profile import PROFILE
from src.utils.csv_data import parse_stamp_csv, render_csv

COLS = [c["key"] for c in PROFILE["stamp_columns"]]


def _parse(rows):
    return parse_stamp_csv(render_csv(rows, COLS), PROFILE["stamp_columns"])


def test_demo_csv_round_trips_and_keeps_out_of_order_rows():
    rows = demo_stamp_rows()
    parsed = _parse(rows)
    assert len(parsed) == len(rows)
    clocks = [r["clock_seconds"] for r in parsed if r["source"] == "board"]
    assert clocks != sorted(clocks)


def test_duplicate_beat_within_machine_is_rejected():
    rows = demo_stamp_rows()
    rows[1] = {**rows[0]}
    with pytest.raises(ValueError, match="拍号重复"):
        _parse(rows)


def test_scene_missing_one_machine_is_rejected():
    rows = [r for r in demo_stamp_rows() if not (r["scene_id"] == "SC-02" and r["source"] == "pad")]
    with pytest.raises(ValueError, match="SC-02"):
        _parse(rows)


def test_pad_row_carrying_bridge_voltage_is_rejected():
    rows = [dict(r) for r in demo_stamp_rows()]
    pad = next(r for r in rows if r["source"] == "pad")
    pad["bridge_1"] = 1.23
    with pytest.raises(ValueError, match="不应携带桥路电压"):
        _parse(rows)


def test_pad_pending_row_is_rejected():
    rows = [dict(r) for r in demo_stamp_rows()]
    pad = next(r for r in rows if r["source"] == "pad")
    pad["role"] = "pending"
    with pytest.raises(ValueError, match="待处理拍只允许来自舞板机"):
        _parse(rows)


def test_inconsistent_tempo_within_scene_is_rejected():
    rows = [dict(r) for r in demo_stamp_rows()]
    boards = [r for r in rows if r["scene_id"] == "SC-01" and r["source"] == "board"]
    boards[0]["tempo_bpm"] = 96
    with pytest.raises(ValueError, match="速度"):
        _parse(rows)


def test_board_pending_with_reference_pressure_is_rejected():
    rows = [dict(r) for r in demo_stamp_rows()]
    pending = next(r for r in rows if r["source"] == "board" and r["role"] == "pending")
    pending["left_ref"] = 2.0
    with pytest.raises(ValueError, match="不应携带参考压力"):
        _parse(rows)


def test_unknown_source_choice_is_rejected():
    rows = [dict(r) for r in demo_stamp_rows()]
    rows[0]["source"] = "phone"
    with pytest.raises(ValueError, match="board / pad"):
        _parse(rows)
