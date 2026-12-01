def classify(sample, left, right, threshold):
    left_active, right_active = left >= threshold, right >= threshold
    names = {(True, True): "双区触发", (True, False): "左区触发",
             (False, True): "右区触发", (False, False): "静默"}
    return {"sample_id": sample, "left_force": round(float(left), 4),
            "right_force": round(float(right), 4), "peak": round(float(max(left, right)), 4),
            "decision": names[left_active, right_active]}


def project_handoff(result):
    rows = sorted(result["rows"], key=lambda row: row["sample_id"])
    channels = {
        "舞台左": [row["sample_id"] for row in rows if row["decision"] in ("左区触发", "双区触发")],
        "舞台右": [row["sample_id"] for row in rows if row["decision"] in ("右区触发", "双区触发")],
    }
    return {"rows": rows, "sound_channels": channels,
            "mute_cues": [row["sample_id"] for row in rows if row["decision"] == "静默"]}


def _beat_key(row):
    try:
        return 0, int(row["sample_id"])
    except (TypeError, ValueError):
        return 1, row["sample_id"]


def project_scene_handoff(scene):
    """幕级交接视图：音响清单沿用舞板拍号，按拍号数值排序。"""
    rows = sorted(scene.result["rows"], key=_beat_key)
    return {
        "scene_id": scene.scene_id,
        "dataset_id": scene.dataset_id,
        "status": scene.status,
        "ambiguous": scene.result["ambiguous"],
        "handoff_blocked": scene.result["handoff_blocked"],
        "canonical_method": scene.result["canonical_method"],
        "half_beat_seconds": scene.result["half_beat_seconds"],
        "rows": rows,
        "sound_channels": {
            "舞台左": [row["sample_id"] for row in rows if row["decision"] in ("左区触发", "双区触发")],
            "舞台右": [row["sample_id"] for row in rows if row["decision"] in ("右区触发", "双区触发")],
        },
        "mute_cues": [row["sample_id"] for row in rows if row["decision"] == "静默"],
    }
