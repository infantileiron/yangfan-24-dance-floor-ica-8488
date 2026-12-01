from itertools import permutations
import warnings

import numpy as np
from sklearn.decomposition import FastICA
from sklearn.exceptions import ConvergenceWarning

BRIDGES = tuple(f"bridge_{n}" for n in range(1, 5))
REFERENCES = ("left_ref", "right_ref")

DEFAULT_MIN_FIT = 40
DEFAULT_MIN_HOLDOUT = 12
# 对拍场景以“幕”为单位，跺脚数量少，门槛由幕级口径另行保证。
MIN_FIT_FOR_ICA = 6


def matrix(rows, keys):
    return np.asarray([[row[key] for key in keys] for row in rows], dtype=float)


def fit_model(rows, min_fit=MIN_FIT_FOR_ICA):
    """仅用参考跺脚拟合两成分 FastICA，并按独立压力垫固定成分顺序与量纲。"""
    fit = [row for row in rows if row["split"] == "参考"]
    if len(fit) < min_fit:
        raise ValueError(f"参考跺脚不足，至少需要 {min_fit} 个。")
    if any(row[key] is None for row in fit for key in REFERENCES):
        raise ValueError("参考跺脚必须包含左右独立压力垫读数。")
    x_fit = matrix(fit, BRIDGES)
    refs = matrix(fit, REFERENCES)
    if np.linalg.matrix_rank(x_fit - x_fit.mean(axis=0)) < 2 or (refs.std(axis=0) < 1e-6).any():
        raise ValueError("读数秩不足或参考垫缺少幅度变化。请重新采集两路独立脚步。")
    model = FastICA(n_components=2, whiten="unit-variance", random_state=24, max_iter=500, tol=1e-4)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        try:
            sources = model.fit_transform(x_fit)
        except ConvergenceWarning as exc:
            raise ValueError("解混未收敛，请检查参考跺脚是否包含足够的单区变化。") from exc
    corr = np.corrcoef(sources.T, refs.T)[:2, 2:]
    order = max(permutations(range(2)), key=lambda idx: sum(abs(corr[i, j]) for j, i in enumerate(idx)))
    pairs = np.array([corr[i, j] for j, i in enumerate(order)])
    if (np.abs(pairs) < 0.65).any():
        raise ValueError("解混源与独立压力垫无法可靠对齐。")
    gains = np.array([np.linalg.lstsq(
        np.column_stack((sources[:, idx], np.ones(len(sources)))), refs[:, channel], rcond=None
    )[0] for channel, idx in enumerate(order)])
    return model, order, gains, np.abs(pairs)


def predict_rows(model, order, gains, samples):
    components = model.transform(matrix(samples, BRIDGES))[:, order]
    return components * gains[:, 0] + gains[:, 1]


def separate(rows):
    fit = [row for row in rows if row["split"] == "参考"]
    holdout = [row for row in rows if row["split"] == "留出"]
    pending = [row for row in rows if row["split"] == "待处理"]
    if len(fit) < DEFAULT_MIN_FIT or len(holdout) < DEFAULT_MIN_HOLDOUT or not pending:
        raise ValueError(
            f"至少需要 {DEFAULT_MIN_FIT} 个参考拍、{DEFAULT_MIN_HOLDOUT} 个留出拍及一个待处理拍。")
    if any(row[key] is None for row in fit + holdout for key in REFERENCES):
        raise ValueError("参考拍和留出拍必须包含左右独立压力垫读数。")
    model, order, gains, pairs = fit_model(rows, min_fit=DEFAULT_MIN_FIT)
    mae = np.abs(predict_rows(model, order, gains, holdout) - matrix(holdout, REFERENCES)).mean(axis=0)
    return pending, predict_rows(model, order, gains, pending), mae, pairs
