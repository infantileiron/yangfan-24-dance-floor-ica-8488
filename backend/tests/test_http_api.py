"""HTTP 层端到端冒烟测试：TestClient + SQLite + 依赖覆盖，不起容器。"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.config import settings
from src.main import app
from src.models.base import Base
from src.routes.dependencies import analyst, current_account, reviewer
from src.services import audit, datasets, scene_executor, scene_exports, scene_reviews, scenes
from src.business.demo import demo_stamp_rows
from src.utils.csv_data import render_csv
from src.business.profile import PROFILE


class FakeRedis:
    def pipeline(self):
        class Pipe:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def lpush(self, *args):
                pass

            def ltrim(self, *args):
                pass

            def execute(self):
                pass

        return Pipe()


@pytest.fixture()
def client(monkeypatch):
    engine = create_engine("sqlite+pysqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(settings, "Session", factory)
    monkeypatch.setattr(settings, "engine", engine)
    # 表已在测试引擎上建好；lifespan 里的 migrate 仍绑定旧引擎，直接短路。
    import src.main as main_module
    monkeypatch.setattr(main_module, "migrate", lambda *_args, **_kwargs: None)
    for module in (audit, datasets, scenes, scene_executor, scene_reviews, scene_exports):
        monkeypatch.setattr(module, "Session", factory)
    monkeypatch.setattr(scenes, "redis", FakeRedis())

    account = type("Account", (), {"email": "analyst@demo.local", "role": "analyst"})()
    app.dependency_overrides[current_account] = lambda: account
    app.dependency_overrides[analyst] = lambda: account
    app.dependency_overrides[reviewer] = lambda: type(
        "Account", (), {"email": "reviewer@demo.local", "role": "reviewer"})()
    yield TestClient(app), factory
    app.dependency_overrides.clear()


def _stamp_csv():
    return render_csv(demo_stamp_rows(), [c["key"] for c in PROFILE["stamp_columns"]])


def test_full_scene_workflow_over_http(client):
    http, factory = client
    # 未带令牌一律 401
    app.dependency_overrides.clear()
    assert http.get("/api/scene-runs").status_code == 401
    app.dependency_overrides[current_account] = lambda: type(
        "Account", (), {"email": "analyst@demo.local", "role": "analyst"})()
    app.dependency_overrides[analyst] = lambda: app.dependency_overrides[current_account]()
    app.dependency_overrides[reviewer] = lambda: type(
        "Account", (), {"email": "reviewer@demo.local", "role": "reviewer"})()

    imported = http.post("/api/stamp-datasets", json={"name": "双机录制.csv", "csv": _stamp_csv()})
    assert imported.status_code == 200, imported.text
    dataset_id = imported.json()["id"]
    assert imported.json()["scene_ids"] == ["SC-01", "SC-02"]

    queued = http.post("/api/scene-runs", json={
        "dataset_id": dataset_id, "label": "按幕对拍", "parameter": 1.6})
    assert queued.status_code == 202, queued.text
    assert len(queued.json()["created"]) == 2

    # 模拟 worker 按幕续跑
    for _ in range(2):
        job = scene_executor.claim()
        scene_executor.execute(job)
    assert scene_executor.claim() is None

    listing = http.get("/api/scene-runs").json()
    assert {item["status"] for item in listing} == {"succeeded"}

    sync_id = listing[0]["id"]
    detail = http.get(f"/api/scene-runs/{sync_id}")
    assert detail.status_code == 200
    result = detail.json()["result"]
    assert result["canonical_method"] == "theil_sen"
    assert result["ambiguous"] is False

    cues = http.get(f"/api/domain/scene-sound-cues/{sync_id}").json()
    # 音响清单沿用舞板拍号，且按拍号数值排序
    beats = [row["sample_id"] for row in cues["rows"]]
    assert beats == sorted(beats, key=int)
    assert set(cues["sound_channels"]) == {"舞台左", "舞台右"}

    # 未签发不能导出交接单
    assert http.get(f"/api/scene-runs/{sync_id}/handoff.csv").status_code == 409

    sample = cues["rows"][0]["sample_id"]
    review = http.post(f"/api/scene-runs/{sync_id}/review", json={
        "decision": "approve", "samples": [sample], "note": "核对无误，同意交接。"})
    assert review.status_code == 201, review.text
    # 重复签发被幂等挡下
    repeat = http.post(f"/api/scene-runs/{sync_id}/review", json={
        "decision": "approve", "samples": [sample], "note": "核对无误，同意交接。"})
    assert repeat.status_code == 409

    handoff = http.get(f"/api/scene-runs/{sync_id}/handoff.csv")
    assert handoff.status_code == 200
    assert "text/csv" in handoff.headers["content-type"]
    assert sample in handoff.text

    audit = http.get("/api/audit").json()
    actions = {event["action"] for event in audit}
    assert {"scene_queued", "scene_succeeded", "scene_review_approve"} <= actions


def test_viewer_cannot_submit_scene_run(client):
    from fastapi import HTTPException
    http, _ = client

    def forbid():
        raise HTTPException(403, "仅分析员可以导入数据并提交计算。")

    app.dependency_overrides[analyst] = forbid
    response = http.post("/api/scene-runs", json={
        "dataset_id": "x" * 36, "label": "x", "parameter": 1.6})
    assert response.status_code == 403


def test_duplicate_stamp_import_is_deduped(client):
    http, _ = client
    payload = {"name": "双机录制.csv", "csv": _stamp_csv()}
    first = http.post("/api/stamp-datasets", json=payload).json()
    second = http.post("/api/stamp-datasets", json=payload).json()
    assert first["id"] == second["id"] and second["created"] is False
