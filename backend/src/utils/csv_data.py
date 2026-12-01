import csv
import hashlib
import io
import json
import math


def parse_csv(contents, columns):
    keys = [field["key"] for field in columns]
    try:
        reader = csv.DictReader(io.StringIO(contents.lstrip("\ufeff"), newline=""), strict=True)
        if reader.fieldnames != keys:
            raise ValueError(f"CSV 表头应按此顺序填写：{', '.join(keys)}")
        rows = []
        seen = set()
        for line, record in enumerate(reader, start=2):
            if len(rows) == 5000:
                raise ValueError("每份数据最多 5,000 条。")
            if None in record or None in record.values():
                raise ValueError(f"第 {line} 行列数与表头不符。")
            converted = {field["key"]: coerce(record[field["key"]].strip(), field, line) for field in columns}
            sample = converted["sample_id"]
            if sample in seen:
                raise ValueError(f"第 {line} 行样本编号重复：{sample}")
            seen.add(sample)
            rows.append(converted)
    except csv.Error as exc:
        raise ValueError(f"CSV 格式错误：{exc}") from exc
    if not rows:
        raise ValueError("CSV 至少需要一条记录。")
    return rows


def coerce(value, field, line):
    label = f"第 {line} 行「{field['label']}」"
    if not value:
        if field.get("optional"):
            return None
        raise ValueError(f"{label}不能为空。")
    if field["type"] == "text":
        if len(value) > 120:
            raise ValueError(f"{label}最多 120 字符。")
        if field.get("choices") and value not in field["choices"]:
            raise ValueError(f"{label}应为 {' / '.join(field['choices'])}。")
        return value
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label}应为数字。") from exc
    if not math.isfinite(number) or number < field.get("min", -math.inf) or number > field.get("max", math.inf):
        raise ValueError(f"{label}超出允许范围。")
    if field["type"] == "integer":
        if not number.is_integer():
            raise ValueError(f"{label}应为整数。")
        return int(number)
    return 0.0 if number == 0 else number


def parse_stamp_csv(contents, columns):
    """解析双机分开录制的逐拍数据（舞板机 / 压力垫机，按幕归零的本机钟）。"""
    keys = [field["key"] for field in columns]
    try:
        reader = csv.DictReader(io.StringIO(contents.lstrip("\ufeff"), newline=""), strict=True)
        if reader.fieldnames != keys:
            raise ValueError(f"CSV 表头应按此顺序填写：{', '.join(keys)}")
        rows = []
        seen = set()
        for line, record in enumerate(reader, start=2):
            if len(rows) == 5000:
                raise ValueError("每份数据最多 5,000 条。")
            if None in record or None in record.values():
                raise ValueError(f"第 {line} 行列数与表头不符。")
            converted = {field["key"]: coerce(record[field["key"]].strip(), field, line) for field in columns}
            identity = (converted["source"], converted["scene_id"], converted["beat_no"])
            if identity in seen:
                raise ValueError(
                    f"第 {line} 行拍号重复：{converted['source']} / {converted['scene_id']} / {converted['beat_no']}")
            seen.add(identity)
            rows.append(converted)
    except csv.Error as exc:
        raise ValueError(f"CSV 格式错误：{exc}") from exc
    if not rows:
        raise ValueError("CSV 至少需要一条记录。")
    validate_stamp_rows(rows)
    return rows


def validate_stamp_rows(rows):
    """跨字段口径校验：分机字段必填、速度按幕一致、待处理拍只来自舞板机。"""
    scenes = {}
    for row in rows:
        scenes.setdefault(row["scene_id"], []).append(row)
    for scene_id, scene_rows in scenes.items():
        sources = {row["source"] for row in scene_rows}
        if "board" not in sources or "pad" not in sources:
            raise ValueError(f"幕 {scene_id} 必须同时包含舞板机（board）与压力垫机（pad）记录。")
        roles = {(row["source"], row["role"]) for row in scene_rows}
        for required in (("board", "reference"), ("pad", "reference"),
                         ("board", "holdout"), ("pad", "holdout"), ("board", "pending")):
            if required not in roles:
                raise ValueError(f"幕 {scene_id} 缺少 {required[0]} 机的 {required[1]} 记录。")
        for row in scene_rows:
            if row["source"] == "board":
                if row["tempo_bpm"] is None:
                    raise ValueError(f"幕 {scene_id} 的舞板记录缺少速度（tempo_bpm）。")
                if row["clock_seconds"] is None:
                    raise ValueError(f"幕 {scene_id} 的舞板记录缺少本机钟读数。")
                if any(row[f"bridge_{n}"] is None for n in range(1, 5)):
                    raise ValueError(f"幕 {scene_id} 的舞板记录必须包含四路桥路电压。")
                if row["role"] in ("reference", "holdout") and (
                        row["left_ref"] is None or row["right_ref"] is None):
                    raise ValueError(f"幕 {scene_id} 的舞板参考/留出跺脚缺少对齐用参考压力。")
                if row["role"] == "pending" and (
                        row["left_ref"] is not None or row["right_ref"] is not None):
                    raise ValueError(f"幕 {scene_id} 的舞板待处理拍不应携带参考压力。")
            if row["source"] == "pad":
                if row["clock_seconds"] is None:
                    raise ValueError(f"幕 {scene_id} 的压力垫记录缺少本机钟读数。")
                if any(row[f"bridge_{n}"] is not None for n in range(1, 5)):
                    raise ValueError(f"幕 {scene_id} 的压力垫记录不应携带桥路电压。")
                if row["role"] in ("reference", "holdout") and (
                        row["left_ref"] is None or row["right_ref"] is None):
                    raise ValueError(f"幕 {scene_id} 的参考/留出跺脚必须带左右压力垫读数。")
                if row["role"] == "pending":
                    raise ValueError(f"幕 {scene_id} 的待处理拍只允许来自舞板机。")
        tempos = {row["tempo_bpm"] for row in scene_rows
                  if row["source"] == "board" and row["tempo_bpm"] is not None}
        if len(tempos) > 1:
            raise ValueError(f"幕 {scene_id} 的速度（tempo_bpm）不一致。")


def digest(rows):
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def spreadsheet_safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def render_csv(rows, keys, protect=False):
    target = io.StringIO(newline="")
    writer = csv.DictWriter(target, keys)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: spreadsheet_safe(row[key]) if protect else row[key] for key in keys})
    return target.getvalue()
