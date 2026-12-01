"""按幕编排对拍、解混与触发拍生成。"""
import numpy as np

from .clock_sync import CANONICAL_PRIORITY, SyncError, paired_rows, sync_scene
from .handoff import classify
from .separation import fit_model, predict_rows


def _method_outcome(fit, stamps, parameter):
    """一套对法下完整跑一遍 ICA 解混，返回该对法的全部产物。"""
    rows = paired_rows(fit)
    model, order, gains, correlation = fit_model(rows)
    holdout = [row for row in rows if row["split"] == "留出"]
    holdout_ref = np.asarray([[row["left_ref"], row["right_ref"]] for row in holdout])
    mae = np.abs(predict_rows(model, order, gains, holdout) - holdout_ref).mean(axis=0)
    pending_boards = sorted(
        (row for row in stamps if row["source"] == "board" and row["role"] == "pending"),
        key=lambda row: row["clock_seconds"])
    pending_rows = [{
        "sample_id": str(board["beat_no"]),
        "split": "待处理",
        "bridge_1": board["bridge_1"], "bridge_2": board["bridge_2"],
        "bridge_3": board["bridge_3"], "bridge_4": board["bridge_4"],
    } for board in pending_boards]
    pressures = predict_rows(model, order, gains, pending_rows)
    cues = [classify(row["sample_id"], left, right, parameter)
            for row, (left, right) in zip(pending_rows, pressures)]
    return {
        "fit": fit,
        "cues": cues,
        "mae": [round(float(value), 5) for value in mae],
        "correlation": [round(float(value), 5) for value in correlation],
        "reference_pairs": len(fit.pairs),
        "holdout_pairs": len(fit.holdout_pairs),
    }


def adjudicate(scene_id, tempo_bpm, half_beat, parameter, fits, outcomes, failures):
    """汇总各对法结果，决定首选对法与待核/冻结状态（纯函数，便于单测）。"""
    eligible = list(outcomes)
    if not eligible:
        raise SyncError("没有任何对法通过参考跺脚半拍门槛与留出验收："
                        + "；".join(f"{name}：{reason}" for name, reason in failures.items()))
    method_cards = []
    for name, fit in fits.items():
        card = {
            "method": name,
            "rate": round(fit.rate, 6) if fit.rate == fit.rate else None,
            "offset_seconds": round(fit.offset, 6) if fit.offset == fit.offset else None,
            "reference_max_residual_seconds":
                round(fit.ref_max_residual, 5) if fit.ref_max_residual == fit.ref_max_residual else None,
            "reference_rmse_seconds":
                round(fit.ref_rmse, 5) if fit.ref_rmse == fit.ref_rmse else None,
            "holdout_max_residual_seconds":
                round(fit.holdout_max_residual, 5) if fit.holdout_max_residual is not None else None,
            "holdout_rmse_seconds":
                round(fit.holdout_rmse, 5) if fit.holdout_rmse is not None else None,
            "usable": fit.valid and name in outcomes,
            "reason": fit.reason or failures.get(name),
        }
        if name in outcomes:
            card.update({"holdout_mae": outcomes[name]["mae"],
                         "alignment_correlation": outcomes[name]["correlation"]})
        method_cards.append(card)

    canonical = next(name for name in (item.value for item in CANONICAL_PRIORITY) if name in eligible)
    decision_sets = {name: tuple(cue["decision"] for cue in outcomes[name]["cues"])
                     for name in eligible}
    ambiguous = len(set(decision_sets.values())) > 1
    chosen = outcomes[canonical]
    block_reasons = ["多套对法在参考跺脚上均优于半拍，但解混后的触发拍不一致，本幕标待核。"] \
        if ambiguous else []

    return {
        "scene_id": scene_id,
        "tempo_bpm": tempo_bpm,
        "half_beat_seconds": round(half_beat, 5),
        "trigger_force": parameter,
        "canonical_method": canonical,
        "ambiguous": ambiguous,
        "handoff_blocked": ambiguous,
        "block_reasons": block_reasons,
        "methods": method_cards,
        "rows": chosen["cues"],
        "summary": (f"{len(chosen['cues'])} 条 cue 按舞板拍号生成；"
                    f"首选对法 {canonical}，{'触发拍存在分歧待核' if ambiguous else '各对法触发拍一致'}。"),
        "notes": ["钟面只在幕内有效，换幕两台钟归零后需重新对拍。",
                  "留出跺脚只用于验收，不参与钟差与走速拟合。",
                  "音响 cue 清单沿用舞板机拍号。"],
    }


def process_scene(stamps, parameter):
    """一幕的完整计算，返回可持久化的结果字典；口径不成立时抛 SyncError/ValueError。

    门槛顺序：参考跺脚半拍对拍 → 留出跺脚半拍验收 → ICA 解混。
    全部通过的对法之间若触发拍不一致，幕标待核并冻结交接；
    没有任何对法走通时抛异常，幕记为 failed。
    """
    half_beat, fits, _ = sync_scene(stamps)
    scene_id = next(iter({row["scene_id"] for row in stamps}))
    tempo_bpm = next(row["tempo_bpm"] for row in stamps
                     if row["source"] == "board" and row["tempo_bpm"] is not None)
    outcomes = {}
    failures = {}
    for name, fit in fits.items():
        if not fit.valid:
            failures[name] = fit.reason
            continue
        try:
            outcomes[name] = _method_outcome(fit, stamps, parameter)
        except ValueError as exc:
            failures[name] = str(exc)
    return adjudicate(scene_id, tempo_bpm, half_beat, parameter, fits, outcomes, failures)
