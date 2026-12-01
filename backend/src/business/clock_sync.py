"""双机录制按幕对拍。

舞板机与压力垫机分开录制，换幕时两台钟各自归零，因此时钟只在同一幕内可比。
乱序到达的录制数据先按 ``scene_id`` 归组、再按各机 ``clock_seconds`` 排序。

对拍模型把压力垫时间映射到舞板时间轴：

    pad_seconds = rate * board_seconds + offset

参考跺脚同时踩在板与垫上，用于拟合钟差 ``offset`` 与走速 ``rate``；
留出跺脚不参与拟合，只用来验收。半拍时长由该幕速度（BPM）决定。
"""
from dataclasses import dataclass, field

import numpy as np
from sklearn.linear_model import TheilSenRegressor

from src.constants.workflow import StampRole, SyncMethod

FIT_ROLE = StampRole.REFERENCE.value
CHECK_ROLE = StampRole.HOLDOUT.value
# 当多套对法都可用时的首选（稳健斜率优先），其余作为对照。
CANONICAL_PRIORITY = (SyncMethod.THEIL_SEN, SyncMethod.OLS, SyncMethod.MEDIAN_OFFSET)
MIN_REFERENCE_PAIRS = 3
MIN_HOLDOUT_PAIRS = 1


class SyncError(ValueError):
    """对拍输入口径不成立。"""


@dataclass
class MethodFit:
    method: str
    rate: float
    offset: float
    pairs: list                       # [(board_row, pad_row, residual_seconds), ...]
    ref_max_residual: float
    ref_rmse: float
    holdout_pairs: list = field(default_factory=list)
    holdout_max_residual: float | None = None
    holdout_rmse: float | None = None
    reason: str | None = None         # 对法失效或验收失败的诊断

    @property
    def valid(self):
        return self.reason is None


def half_beat_seconds(tempo_bpm):
    return 60.0 / float(tempo_bpm) / 2.0


def _nearest_pairs(board_rows, pad_rows, rate, offset, half_beat):
    """在 ``pad ≈ rate*board + offset`` 邻域内贪心最近邻配对，残差以秒计。

    两台机器对同一次跺脚登记同一个舞板拍号，配对必须拍号一致；再要求时间差
    不超过半拍。这样错位超过半拍的跺脚不会被错配到相邻拍而“残差变小”。
    """
    boards = sorted(board_rows, key=lambda row: row["clock_seconds"])
    pads = sorted(pad_rows, key=lambda row: row["clock_seconds"])
    available = list(pads)
    pairs = []
    for board in boards:
        expected = rate * board["clock_seconds"] + offset
        candidates = [pad for pad in available if pad["beat_no"] == board["beat_no"]]
        nearest, residual = None, None
        for pad in candidates:
            delta = abs(pad["clock_seconds"] - expected)
            if residual is None or delta < residual:
                nearest, residual = pad, delta
        if nearest is not None and residual <= half_beat:
            pairs.append((board, nearest, float(residual)))
            available.remove(nearest)
    return pairs


def _residuals(pairs):
    deltas = np.array([residual for _, _, residual in pairs], dtype=float)
    return float(deltas.max()), float(np.sqrt((deltas ** 2).mean()))


def _fit_one(method, board_ref, pad_ref, half_beat):
    raw = _nearest_pairs(board_ref, pad_ref, 1.0, 0.0, half_beat)
    if len(raw) < MIN_REFERENCE_PAIRS:
        return None, f"参考跺脚仅配对 {len(raw)} 对，至少需要 {MIN_REFERENCE_PAIRS} 对。"
    x = np.array([board["clock_seconds"] for board, _, _ in raw], dtype=float)
    y = np.array([pad["clock_seconds"] for _, pad, _ in raw], dtype=float)
    if method is SyncMethod.MEDIAN_OFFSET:
        rate, offset = 1.0, float(np.median(y - x))
    elif method is SyncMethod.OLS:
        if np.ptp(x) < 1e-9:
            return None, "参考跺脚舞板时间没有跨度，无法估计走速。"
        rate, offset = (float(value) for value in np.polyfit(x, y, 1))
    else:
        if np.ptp(x) < 1e-9:
            return None, "参考跺脚舞板时间没有跨度，无法估计走速。"
        regressor = TheilSenRegressor(random_state=24)
        regressor.fit(x.reshape(-1, 1), y)
        rate, offset = float(regressor.coef_[0]), float(regressor.intercept_)
    if not np.isfinite(rate) or not np.isfinite(offset) or rate <= 0:
        return None, "拟合出的走速或钟差无效。"
    pairs = _nearest_pairs(board_ref, pad_ref, rate, offset, half_beat)
    if len(pairs) < MIN_REFERENCE_PAIRS:
        return None, f"按拟合钟面重配后参考跺脚仅剩 {len(pairs)} 对。"
    ref_max, ref_rmse = _residuals(pairs)
    return MethodFit(method=method.value, rate=rate, offset=offset,
                     pairs=pairs, ref_max_residual=ref_max, ref_rmse=ref_rmse), None


def _evaluate_holdout(fit, board_check, pad_check, half_beat):
    fit.holdout_pairs = _nearest_pairs(board_check, pad_check, fit.rate, fit.offset, half_beat)
    if len(fit.holdout_pairs) < MIN_HOLDOUT_PAIRS:
        fit.reason = f"留出跺脚无法在半拍内配对（仅 {len(fit.holdout_pairs)} 对），不予交接。"
        return
    fit.holdout_max_residual, fit.holdout_rmse = _residuals(fit.holdout_pairs)
    if fit.holdout_max_residual > half_beat:
        fit.reason = (f"留出跺脚对拍最大误差 {fit.holdout_max_residual:.4f}s 超过半拍 "
                      f"{half_beat:.4f}s，不予交接。")


def sync_scene(stamps):
    """对一幕的乱序录制数据完成全部对法的拟合与留出验收。

    返回 ``(half_beat, fits, pending_boards)``；``fits`` 键为对法名。
    任一输入口径不成立时抛 :class:`SyncError`。
    """
    scene_ids = {row["scene_id"] for row in stamps}
    if len(scene_ids) != 1:
        raise SyncError("对拍必须在单幕内进行。")
    boards = [row for row in stamps if row["source"] == "board"]
    pads = [row for row in stamps if row["source"] == "pad"]
    if not boards or not pads:
        raise SyncError("每幕必须同时包含舞板机与压力垫机的录制数据。")
    tempos = {row["tempo_bpm"] for row in boards if row["tempo_bpm"] is not None}
    if len(tempos) != 1:
        raise SyncError("一幕内舞板记录的速度（BPM）缺失或不一致。")
    half_beat = half_beat_seconds(next(iter(tempos)))

    def role_rows(rows, role):
        return [row for row in rows if row["role"] == role]

    board_ref, pad_ref = role_rows(boards, FIT_ROLE), role_rows(pads, FIT_ROLE)
    board_check, pad_check = role_rows(boards, CHECK_ROLE), role_rows(pads, CHECK_ROLE)
    pending = sorted(role_rows(boards, StampRole.PENDING.value), key=lambda row: row["clock_seconds"])
    if not board_ref or not pad_ref:
        raise SyncError("每幕需要两台机器各自的参考跺脚。")
    if not board_check or not pad_check:
        raise SyncError("每幕需要两台机器各自的留出跺脚用于独立验收。")
    if not pending:
        raise SyncError("每幕至少需要一个待处理拍。")
    if any(row["role"] == StampRole.PENDING.value for row in pads):
        raise SyncError("待处理拍只来自舞板机，压力垫机不登记待处理拍。")

    fits = {}
    for method in SyncMethod:
        fit, reason = _fit_one(method, board_ref, pad_ref, half_beat)
        if fit is None:
            fit = MethodFit(method=method.value, rate=float("nan"), offset=float("nan"),
                            pairs=[], ref_max_residual=float("nan"), ref_rmse=float("nan"), reason=reason)
        elif fit.ref_max_residual > half_beat:
            fit.reason = (f"参考跺脚对拍最大误差 {fit.ref_max_residual:.4f}s 超过半拍 "
                          f"{half_beat:.4f}s。")
        else:
            _evaluate_holdout(fit, board_check, pad_check, half_beat)
        fits[method.value] = fit
    return half_beat, fits, pending


def paired_rows(fit):
    """把配对成功的跺脚拼成解混算法需要的行（板测量 + 垫参考）。"""
    rows = []
    for role, pairs in ((FIT_ROLE, fit.pairs), (CHECK_ROLE, fit.holdout_pairs)):
        split = "参考" if role == FIT_ROLE else "留出"
        for board, pad, _ in pairs:
            rows.append({
                "sample_id": f'{board["scene_id"]}:{board["beat_no"]}',
                "split": split,
                "bridge_1": board["bridge_1"], "bridge_2": board["bridge_2"],
                "bridge_3": board["bridge_3"], "bridge_4": board["bridge_4"],
                "left_ref": pad["left_ref"], "right_ref": pad["right_ref"],
            })
    return rows
