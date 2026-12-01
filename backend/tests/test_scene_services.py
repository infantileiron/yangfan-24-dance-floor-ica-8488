"""幕级服务测试：SQLite 内存库 + 假 Redis，不依赖外部容器。"""
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from src.business.demo import demo_stamp_rows
from src.config import settings
from src.constants.workflow import Decision, SceneStatus
from src.models.base import Base
from src.models.dataset import Dataset
from src.models.scene import SceneSync
from src.services import scene_executor, scenes
from src.services.datasets import save_in


class FakeRedis:
    def __init__(self):
        self.items = []

    def pipeline(self):
        outer = self

        class Pipe:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def lpush(self, key, value):
                outer.items.append((key, value))

            def ltrim(self, *args):
                pass

            def execute(self):
                pass

        return Pipe()


@pytest.fixture()
def session_factory(monkeypatch):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "Session", factory)
    monkeypatch.setattr(scenes, "Session", factory)
    monkeypatch.setattr(scene_executor, "Session", factory)
    monkeypatch.setattr(scenes, "redis", FakeRedis())
    return factory


@pytest.fixture()
def dataset_id(session_factory):
    rows = demo_stamp_rows()
    with session_factory.begin() as db:
        item, _ = save_in(db, "双机录制演示.csv", rows, "analyst@demo.local", audit=False)
        return item.id


def _body(dataset_id, scene_ids=None):
    return type("Body", (), {
        "dataset_id": dataset_id, "label": "幕级对拍", "parameter": 1.6,
        "scene_ids": scene_ids,
    })()


def test_submit_creates_one_sync_per_scene_and_is_idempotent(session_factory, dataset_id):
    first = scenes.submit(_body(dataset_id), "analyst@demo.local")
    assert sorted(first["scene_ids"]) == ["SC-01", "SC-02"]
    assert len(first["created"]) == 2 and first["reused"] == []
    second = scenes.submit(_body(dataset_id), "analyst@demo.local")
    assert len(second["created"]) == 0 and len(second["reused"]) == 2
    with session_factory() as db:
        assert db.scalars(select(SceneSync)).all().__len__() == 2


def test_resume_only_picks_unfinished_scenes(session_factory, dataset_id):
    scenes.submit(_body(dataset_id, ["SC-01", "SC-02"]), "analyst@demo.local")
    job = scene_executor.claim()
    assert job is not None
    scene_executor.execute(job)
    with session_factory() as db:
        first = db.scalars(select(SceneSync).order_by(SceneSync.created_at)).first()
        assert first.status == SceneStatus.SUCCEEDED.value
    # 第二幕仍可领取；已成功的第一幕不会被重复处理
    second_job = scene_executor.claim()
    assert second_job is not None
    scene_executor.execute(second_job)
    assert scene_executor.claim() is None
    with session_factory() as db:
        statuses = sorted(scene.status for scene in db.scalars(select(SceneSync)))
        assert statuses == [SceneStatus.SUCCEEDED.value, SceneStatus.SUCCEEDED.value]


def test_retry_does_not_reissue_after_approval(session_factory, dataset_id):
    from src.services import scene_reviews
    monkeypatch_review_session(session_factory, scene_reviews)
    scenes.submit(_body(dataset_id, ["SC-01"]), "analyst@demo.local")
    scene_executor.execute(scene_executor.claim())
    with session_factory() as db:
        scene = db.scalars(select(SceneSync)).first()
        sync_id = scene.id
        review_body = type("Body", (), {
            "decision": Decision.APPROVE, "samples": [scene.result["rows"][0]["sample_id"]],
            "note": "核对无误，同意交接。",
        })()
    scene_reviews.sign(sync_id, review_body, "reviewer@demo.local")
    # 重复签发必须被唯一约束/服务检查挡住
    with pytest.raises(HTTPException) as exc:
        scene_reviews.sign(sync_id, review_body, "reviewer@demo.local")
    assert exc.value.status_code == 409
    # 已签发幕不允许重新建单
    with pytest.raises(HTTPException) as exc:
        scenes.submit(_body(dataset_id, ["SC-01"]), "analyst@demo.local")
    assert exc.value.status_code == 409


def test_ambiguous_scene_blocks_handoff_export(session_factory, dataset_id, monkeypatch):
    from sqlalchemy.orm.attributes import flag_modified
    from src.services import scene_exports, scene_reviews
    monkeypatch_review_session(session_factory, scene_reviews)
    monkeypatch.setattr(scene_exports, "Session", session_factory)
    scenes.submit(_body(dataset_id, ["SC-01"]), "analyst@demo.local")
    scene_executor.execute(scene_executor.claim())
    with session_factory() as db:
        scene = db.scalars(select(SceneSync)).first()
        sync_id = scene.id
        # 人工把幕标成待核，验证交接冻结
        scene.result["ambiguous"] = True
        scene.result["handoff_blocked"] = True
        scene.result["block_reasons"] = ["触发拍分歧，待核。"]
        flag_modified(scene, "result")
        sample = scene.result["rows"][0]["sample_id"]
        db.commit()
    review_body = type("Body", (), {
        "decision": Decision.APPROVE, "samples": [sample],
        "note": "待核确认：接受首选对法结果。",
    })()
    scene_reviews.sign(sync_id, review_body, "reviewer@demo.local")
    with pytest.raises(HTTPException) as exc:
        scene_exports.handoff_csv(sync_id)
    assert exc.value.status_code == 409 and "待核" in exc.value.detail


def test_holdout_gate_failure_marks_scene_failed(session_factory, dataset_id):
    from sqlalchemy.orm.attributes import flag_modified
    # 直接破坏该幕留出跺脚的垫钟，让所有对法无法通过留出验收
    with session_factory.begin() as db:
        dataset = db.get(Dataset, dataset_id)
        for row in dataset.rows:
            if row["scene_id"] == "SC-02" and row["source"] == "pad" and row["role"] == "holdout":
                row["clock_seconds"] += 0.5
        flag_modified(dataset, "rows")
    scenes.submit(_body(dataset_id, ["SC-02"]), "analyst@demo.local")
    scene_executor.execute(scene_executor.claim())
    with session_factory() as db:
        scene = db.scalars(select(SceneSync)).first()
        assert scene.status == SceneStatus.FAILED.value
        assert "留出" in scene.error


def test_stale_lease_can_be_resumed_within_attempt_limit(session_factory, dataset_id):
    from datetime import timedelta
    from src.models.base import utcnow
    scenes.submit(_body(dataset_id, ["SC-01"]), "analyst@demo.local")
    job = scene_executor.claim()
    # 模拟 worker 中断：租约过期但次数未用尽
    with session_factory.begin() as db:
        scene = db.scalars(select(SceneSync)).first()
        scene.started_at = utcnow() - timedelta(minutes=11)
    resumed = scene_executor.claim()
    assert resumed is not None and resumed[0] == job[0]
    scene_executor.execute(resumed)
    with session_factory() as db:
        scene = db.get(SceneSync, job[0])
        assert scene.status == SceneStatus.SUCCEEDED.value
        assert scene.attempts == 2


def test_submit_unknown_scene_is_rejected(session_factory, dataset_id):
    body = _body(dataset_id, ["SC-404"])
    with pytest.raises(HTTPException) as exc:
        scenes.submit(body, "analyst@demo.local")
    assert exc.value.status_code == 422


def test_submit_parameter_out_of_range_is_rejected(session_factory, dataset_id):
    body = _body(dataset_id)
    body.parameter = 99
    with pytest.raises(HTTPException) as exc:
        scenes.submit(body, "analyst@demo.local")
    assert exc.value.status_code == 422


def monkeypatch_review_session(session_factory, module):
    module.Session = session_factory
