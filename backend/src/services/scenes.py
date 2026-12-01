import logging

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select

from src.business.profile import PROFILE
from src.config.settings import Session, redis
from src.constants.workflow import SceneStatus
from src.models.scene import SceneReview, SceneSync
from src.schemas.resources import scene_view
from src.services import datasets
from src.services.audit import record

WAKE_KEY = "workbench:scene-wake"
logger = logging.getLogger(__name__)


def require_scene(db, scene_id):
    scene = db.get(SceneSync, scene_id)
    if scene is None:
        raise HTTPException(404, "幕计算单不存在。")
    return scene


def list_scenes(dataset_id: str | None = None):
    with Session() as db:
        statement = select(SceneSync).order_by(SceneSync.created_at.desc(), SceneSync.id.desc())
        if dataset_id:
            statement = statement.where(SceneSync.dataset_id == dataset_id)
        return [scene_view(scene) for scene in db.scalars(statement)]


def _stamp_scenes(rows):
    grouped = {}
    for row in rows:
        grouped.setdefault(row["scene_id"], []).append(row)
    return grouped


def submit(body, actor):
    """按幕建单：一幕一单；已完成/运行中的幕不重复签发，已签发的幕拒绝重算。"""
    control = PROFILE["parameter"]
    if not control["min"] <= body.parameter <= control["max"]:
        raise HTTPException(422, f"「{control['label']}」超出允许范围。")
    created, reused, blocked = [], [], []
    with Session.begin() as db:
        dataset = datasets.require(db, body.dataset_id)
        grouped = _stamp_scenes(dataset.rows)
        if not grouped:
            raise HTTPException(422, "该数据版本不包含双机录制的幕数据。")
        scene_ids = body.scene_ids or sorted(grouped)
        unknown = [scene_id for scene_id in scene_ids if scene_id not in grouped]
        if unknown:
            raise HTTPException(422, f"数据版本中不存在这些幕：{', '.join(unknown)}")
        for scene_id in scene_ids:
            existing = db.scalar(select(SceneSync).where(
                SceneSync.dataset_id == dataset.id, SceneSync.scene_id == scene_id))
            if existing is not None:
                review = db.scalar(select(SceneReview).where(SceneReview.scene_sync_id == existing.id))
                if review is not None:
                    blocked.append(scene_id)
                    continue
                reused.append(existing)
                continue
            scene = SceneSync(dataset_id=dataset.id, label=body.label, scene_id=scene_id,
                              parameter=body.parameter, actor=actor)
            db.add(scene)
            db.flush()
            record(db, actor, "scene_queued", scene.id)
            created.append(scene)
        if blocked:
            raise HTTPException(409, f"幕已复核签发，不能重算：{', '.join(blocked)}")
        response = {"created": [scene_view(scene) for scene in created],
                    "reused": [scene_view(scene) for scene in reused],
                    "scene_ids": scene_ids}
    queued = [scene for scene in created + reused if scene.status == SceneStatus.QUEUED.value]
    if queued:
        try:
            with redis.pipeline() as commands:
                for scene in queued:
                    commands.lpush(WAKE_KEY, scene.id)
                commands.ltrim(WAKE_KEY, 0, 199)
                commands.execute()
        except RedisError:
            logger.warning("Redis wake signal failed for scene sync; worker will poll the database.")
    return response
