from random import Random

MIXING = ((1.2, 0.55), (0.7, 1.35), (-0.65, 0.5), (0.3, -0.75))
# 两机时钟关系：pad_seconds = CLOCK_RATE * board_seconds + CLOCK_OFFSET（换幕归零，幕内有效）。
CLOCK_RATE = 1.002
CLOCK_OFFSET = 0.04
CLOCK_JITTER = 0.012
TEMPO_BPM = 120
BEAT = 60.0 / TEMPO_BPM
SCENE_PLAN = (
    ("SC-01", ((4.0, 0.2), (3.1, 3.3), (0.1, 0.4), (0.1, 4.2), (2.2, 0.4), (0.5, 1.9))),
    ("SC-02", ((3.6, 0.3), (2.8, 3.0), (0.2, 0.3), (0.2, 3.8), (2.0, 0.5), (0.4, 2.1))),
)


def demo_rows():
    rng = Random(241129)
    rows = []
    for split, tag, count in (("参考", "T", 240), ("留出", "H", 64), ("待处理", "P", 6)):
        for idx in range(count):
            if tag == "P":
                left, right = [(4, 0.2), (3.1, 3.3), (0.1, 0.4), (0.1, 4.2), (2.2, 0.4), (0.5, 1.9)][idx]
            else:
                left = rng.choice((-1, 1)) * min(7, rng.expovariate(0.65))
                right = rng.choice((-1, 1)) * min(7, rng.expovariate(0.85))
            row = {"sample_id": f"TX-{tag}{idx + 1:02d}", "split": split,
                   "left_ref": left if tag != "P" else None, "right_ref": right if tag != "P" else None}
            for channel, (a, b) in enumerate(MIXING, 1):
                row[f"bridge_{channel}"] = round(a * left + b * right + rng.gauss(0, 0.025), 4)
            rows.append(row)
    return rows


def _board_row(rng, scene_id, role, beat_no, board_seconds, left, right, pending):
    row = {"scene_id": scene_id, "source": "board", "role": role, "beat_no": beat_no,
           "clock_seconds": round(board_seconds + rng.gauss(0, CLOCK_JITTER), 4),
           "tempo_bpm": TEMPO_BPM}
    for channel, (a, b) in enumerate(MIXING, 1):
        row[f"bridge_{channel}"] = round(a * left + b * right + rng.gauss(0, 0.025), 4)
    if pending:
        row["left_ref"], row["right_ref"] = None, None
    else:
        row["left_ref"], row["right_ref"] = round(left, 4), round(right, 4)
    return row


def _pad_row(rng, scene_id, role, beat_no, board_seconds, left, right):
    return {"scene_id": scene_id, "source": "pad", "role": role, "beat_no": beat_no,
            "clock_seconds": round(CLOCK_RATE * board_seconds + CLOCK_OFFSET
                                   + rng.gauss(0, CLOCK_JITTER), 4),
            "tempo_bpm": None, "bridge_1": None, "bridge_2": None,
            "bridge_3": None, "bridge_4": None,
            "left_ref": round(left, 4), "right_ref": round(right, 4)}


def demo_stamp_rows():
    """生成两幕双机录制数据：每幕 28 参考跺脚、12 留出跺脚、6 待处理拍，行序故意打乱。"""
    rng = Random(241130)
    rows = []
    for scene_id, pending_forces in SCENE_PLAN:
        beat = 1
        stamps = []
        for role, count in (("reference", 28), ("holdout", 12)):
            for _ in range(count):
                board_seconds = beat * BEAT
                left = rng.choice((-1, 1)) * min(7, rng.expovariate(0.65))
                right = rng.choice((-1, 1)) * min(7, rng.expovariate(0.85))
                stamps.append((_board_row(rng, scene_id, role, beat, board_seconds, left, right, False),
                               _pad_row(rng, scene_id, role, beat, board_seconds, left, right)))
                beat += 1
        for idx, (left, right) in enumerate(pending_forces):
            board_seconds = beat * BEAT
            stamps.append((_board_row(rng, scene_id, "pending", beat, board_seconds, left, right, True), None))
            beat += 1
        ordered = [row for pair in stamps for row in pair if row is not None]
        shuffled = ordered[:]
        rng.shuffle(shuffled)
        rows.extend(shuffled)
    return rows

