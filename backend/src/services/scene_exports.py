from fastapi import HTTPException, Response

from src.business.handoff import project_scene_handoff
from src.config.settings import Session
from src.constants.workflow import Decision, SceneStatus
from src.schemas.resources import scene_review_view
from src.services import scene_reviews, scenes
from src.utils.csv_data import render_csv

HANDOFF_KEYS = ["sample_id", "left_force", "right_force", "peak", "decision"]


def sound_cues(scene_id):
    """音响 cue 通道表：只暴露成功幕；待核幕仍可查看，但标注冻结交接。"""
    with Session() as db:
        scene = scenes.require_scene(db, scene_id)
        if scene.status != SceneStatus.SUCCEEDED.value or scene.result is None:
            raise HTTPException(409, "幕计算完成后才能生成交接清单。")
        review = scene_reviews.lookup(db, scene_id)
        payload = project_scene_handoff(scene)
        payload["review"] = scene_review_view(review)
        return payload


def handoff_csv(scene_id):
    """已签发幕的交接单；待核/未签发幕一律不导出。"""
    with Session() as db:
        scene = scenes.require_scene(db, scene_id)
        review = scene_reviews.lookup(db, scene_id)
        if review is None or review.decision != Decision.APPROVE.value:
            raise HTTPException(409, "复核员签发后才能下载幕交接单。")
        if scene.result["handoff_blocked"]:
            raise HTTPException(409, "该幕标记待核，交接已冻结。")
        selected = set(review.samples)
        rows = [{**row, "reviewer": review.reviewer, "review_note": review.note}
                for row in scene.result["rows"] if row["sample_id"] in selected]
        contents = render_csv(rows, HANDOFF_KEYS + ["reviewer", "review_note"], protect=True)
        return Response(
            "\ufeff" + contents,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{scene.scene_id}-handoff.csv"'},
        )
