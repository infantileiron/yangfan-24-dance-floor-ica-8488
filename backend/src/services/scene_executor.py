import logging
from datetime import timedelta

from sqlalchemy import and_, or_, select, update

from src.business.clock_sync import SyncError
from src.business.scene_pipeline import process_scene
from src.config.settings import Session
from src.constants.workflow import SceneStatus
from src.models.base import new_id, utcnow
from src.models.dataset import Dataset
from src.models.scene import SceneSync
from src.services.audit import record

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3


def claim():
    """领取一幕；计算中断后租约过期可由任意 worker 续跑，重试次数用尽才判失败。"""
    expired = utcnow() - LEASE
    stale = and_(SceneSync.status == SceneStatus.RUNNING.value, SceneSync.started_at < expired)
    available = or_(SceneSync.status == SceneStatus.QUEUED.value, stale)
    with Session.begin() as db:
        exhausted = db.scalars(
            select(SceneSync).where(stale, SceneSync.attempts >= MAX_ATTEMPTS)
            .with_for_update(skip_locked=True))
        for scene in exhausted:
            scene.status = SceneStatus.FAILED.value
            scene.error = "幕计算多次中断。请重新提交该幕。"
            scene.finished_at = utcnow()
            record(db, "worker", "scene_failed", scene.id)
        scene = db.scalar(
            select(SceneSync).where(available, SceneSync.attempts < MAX_ATTEMPTS)
            .order_by(SceneSync.created_at, SceneSync.id).limit(1).with_for_update(skip_locked=True))
        if scene is None:
            return None
        scene.status = SceneStatus.RUNNING.value
        scene.lease = new_id()
        scene.started_at = utcnow()
        scene.attempts += 1
        dataset = db.get(Dataset, scene.dataset_id)
        stamps = [row for row in dataset.rows if row["scene_id"] == scene.scene_id]
        return scene.id, scene.lease, scene.parameter, stamps


def execute(job):
    scene_id, lease, parameter, stamps = job
    result = None
    error = None
    try:
        result = process_scene(stamps, parameter)
    except SyncError as exc:
        error = str(exc)
    except ValueError as exc:
        error = str(exc)
    except Exception:
        log.exception("Scene %s failed", scene_id)
        error = "对拍或解混失败。请检查该幕录制数据并重新提交。"
    stage = SceneStatus.FAILED.value if error else SceneStatus.SUCCEEDED.value
    with Session.begin() as db:
        change = db.execute(update(SceneSync).where(
            SceneSync.id == scene_id, SceneSync.lease == lease,
            SceneSync.status == SceneStatus.RUNNING.value).values(
            status=stage, result=result, error=error, finished_at=utcnow()))
        if change.rowcount:
            record(db, "worker", f"scene_{stage}", scene_id)
