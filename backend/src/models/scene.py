from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.constants.workflow import SceneStatus
from src.models.base import Base, new_id, utcnow


class SceneSync(Base):
    """一幕的对拍与解混计算单；dataset 与幕号唯一，重试只续跑不重复建单。"""

    __tablename__ = "scene_syncs"
    __table_args__ = (UniqueConstraint("dataset_id", "scene_id", name="one_sync_per_scene"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    label: Mapped[str] = mapped_column(String(100))
    scene_id: Mapped[str] = mapped_column(String(64), index=True)
    parameter: Mapped[float]
    actor: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default=SceneStatus.QUEUED.value, index=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    lease: Mapped[str | None] = mapped_column(String(36))
    attempts: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class SceneReview(Base):
    """幕级复核签发；一幕至多一条，计算中断重试不会重复签发。"""

    __tablename__ = "scene_reviews"
    __table_args__ = (UniqueConstraint("scene_sync_id", name="one_review_per_scene"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    scene_sync_id: Mapped[str] = mapped_column(ForeignKey("scene_syncs.id"))
    decision: Mapped[str] = mapped_column(String(20))
    samples: Mapped[list] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text)
    reviewer: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
