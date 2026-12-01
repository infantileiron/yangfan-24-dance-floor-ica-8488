from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.config.settings import Session
from src.constants.workflow import Decision, SceneStatus
from src.models.scene import SceneReview
from src.schemas.resources import scene_review_view
from src.services import scenes
from src.services.audit import record


def lookup(db, scene_sync_id):
    return db.scalar(select(SceneReview).where(SceneReview.scene_sync_id == scene_sync_id))

def list_reviews():
    with Session() as db:
        return [scene_review_view(review)
                for review in db.scalars(select(SceneReview).order_by(SceneReview.created_at.desc()))]


def sign(scene_id, body, reviewer):
    with Session.begin() as db:
        scene = scenes.require_scene(db, scene_id)
        if scene.status != SceneStatus.SUCCEEDED.value:
            raise HTTPException(409, "幕计算成功后才能签审。")
        if lookup(db, scene_id) is not None:
            raise HTTPException(409, "此幕已有交接决定，重试不会重复签发。")
        result = scene.result
        # 待核幕必须由复核员在 note 中显式确认分歧，避免误交接。
        if result["handoff_blocked"] and body.decision == Decision.APPROVE:
            marker = "待核确认"
            if marker not in body.note:
                raise HTTPException(409, f"该幕标记待核，签发备注须包含「{marker}」以确认接受分歧。")
        valid = {row["sample_id"] for row in result["rows"]}
        samples = list(dict.fromkeys(body.samples))
        if set(samples) - valid:
            raise HTTPException(422, "签审拍号不属于这一幕。")
        if body.decision == Decision.APPROVE and not samples:
            raise HTTPException(422, "签发至少需要勾选一个舞板拍号。")
        review = SceneReview(scene_sync_id=scene_id, decision=body.decision.value, samples=samples,
                             note=body.note, reviewer=reviewer)
        db.add(review)
        record(db, reviewer, f"scene_review_{body.decision.value}", scene_id)
        try:
            db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "此幕已有交接决定，重试不会重复签发。") from exc
        return scene_review_view(review)
