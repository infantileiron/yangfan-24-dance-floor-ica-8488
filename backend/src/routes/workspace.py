from fastapi import APIRouter, Depends

from src.business.profile import PROFILE
from src.config import settings
from src.controllers import workspace
from src.routes.dependencies import analyst, current_account, reviewer
from src.schemas.requests import Import, ReviewRequest, RunRequest, SceneRunRequest
from src.schemas.resources import scene_detail_view
from src.services import audit, datasets, exports, reviews, runs, scene_reviews, scene_exports, scenes

router = APIRouter(dependencies=[Depends(current_account)])


@router.get("/profile")
def profile():
    return PROFILE


@router.get("/datasets")
def list_datasets():
    return datasets.list_datasets()


@router.post("/datasets")
def import_dataset(body: Import, account=Depends(analyst)):
    return datasets.ingest(body.name, body.csv, account.email)


@router.post("/stamp-datasets")
def import_stamp_dataset(body: Import, account=Depends(analyst)):
    """登记双机分开录制、按幕归零的逐拍数据（乱序到达也可，按内容哈希去重）。"""
    return datasets.ingest_stamps(body.name, body.csv, account.email)


router.add_api_route("/datasets/{dataset_id}", workspace.dataset_details, methods=["GET"])
router.add_api_route("/datasets/{dataset_id}/csv", workspace.dataset_csv, methods=["GET"])
router.add_api_route("/datasets/{dataset_id}/stamp-csv", workspace.stamp_dataset_csv, methods=["GET"])


@router.get("/runs")
def list_runs():
    return runs.list_runs()


@router.post("/runs", status_code=202)
def queue_run(body: RunRequest, account=Depends(analyst)):
    return runs.submit(body, account.email)


router.add_api_route("/runs/{run_id}", workspace.run_details, methods=["GET"])
router.add_api_route("/runs/{run_id}/csv", exports.download, methods=["GET"])
router.add_api_route("/runs/{run_id}/handoff.csv", exports.signed_download, methods=["GET"])


@router.post("/runs/{run_id}/review", status_code=201)
def review_run(run_id: str, body: ReviewRequest, account=Depends(reviewer)):
    return reviews.sign(run_id, body, account.email)


router.add_api_route("/reviews", reviews.list_reviews, methods=["GET"])
router.add_api_route("/audit", audit.recent, methods=["GET"])


@router.get("/scene-runs", summary="幕级对拍运行列表")
def list_scene_runs(dataset_id: str | None = None):
    return scenes.list_scenes(dataset_id)


@router.post("/scene-runs", status_code=202, summary="按幕提交双机对拍解混")
def queue_scene_run(body: SceneRunRequest, account=Depends(analyst)):
    """按幕提交对拍解混；各幕独立建单，重试只续跑未完成幕，不重复签发。"""
    return scenes.submit(body, account.email)


@router.get("/scene-runs/{scene_id}", summary="幕级运行详情与各对法指标")
def scene_details(scene_id: str):
    with settings.Session() as db:
        return scene_detail_view(scenes.require_scene(db, scene_id))


@router.post("/scene-runs/{scene_id}/review", status_code=201, summary="幕级复核签发或退回")
def review_scene(scene_id: str, body: ReviewRequest, account=Depends(reviewer)):
    return scene_reviews.sign(scene_id, body, account.email)


@router.get("/scene-reviews", summary="幕级复核记录")
def list_scene_reviews():
    return scene_reviews.list_reviews()


@router.get("/scene-runs/{scene_id}/handoff.csv", summary="幕级已签发交接单导出")
def scene_handoff_csv(scene_id: str):
    return scene_exports.handoff_csv(scene_id)
