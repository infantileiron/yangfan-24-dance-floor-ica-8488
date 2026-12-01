from enum import Enum


class Role(str, Enum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    VIEWER = "viewer"


class Stage(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Decision(str, Enum):
    APPROVE = "approve"
    HOLD = "hold"


class SceneStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class RecordSource(str, Enum):
    BOARD = "board"   # 舞板机：四路桥式电压与舞板拍号
    PAD = "pad"       # 压力垫机：左右独立参考压力


class StampRole(str, Enum):
    REFERENCE = "reference"   # 参考跺脚：参与钟差/走速拟合
    HOLDOUT = "holdout"       # 留出跺脚：只验收，不参与拟合
    PENDING = "pending"       # 待处理拍：解混后生成触发 cue


class SyncMethod(str, Enum):
    MEDIAN_OFFSET = "median_offset"   # 中位偏差，走速固定为 1
    OLS = "ols"                       # 最小二乘直线
    THEIL_SEN = "theil_sen"           # Theil-Sen 稳健斜率
