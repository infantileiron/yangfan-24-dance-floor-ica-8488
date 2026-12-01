import json

from sqlalchemy import func, select

from migrations.bootstrap import migrate
from src.business.demo import demo_rows, demo_stamp_rows
from src.business.profile import PROFILE
from src.config.settings import Session, engine
from src.constants.workflow import Role
from src.models.account import Account
from src.models.dataset import Dataset
from src.services.datasets import save_in
from src.utils.csv_data import parse_csv, parse_stamp_csv, render_csv
from src.utils.passwords import hash_password

PASSWORD = "Yangfan-demo-2026"
STAMP_SEED_NAME = "踏汐_双机分录按幕对拍_2026-11-30.csv"


def seed():
    columns = PROFILE["columns"]
    rows = parse_csv(render_csv(demo_rows(), [column["key"] for column in columns]), columns)
    stamp_columns = PROFILE["stamp_columns"]
    stamp_rows = parse_stamp_csv(
        render_csv(demo_stamp_rows(), [column["key"] for column in stamp_columns]), stamp_columns)
    with Session.begin() as db:
        for role in Role:
            email = f"{role.value}@demo.local"
            if db.get(Account, email) is None:
                db.add(Account(email=email, role=role.value, password_hash=hash_password(PASSWORD)))
        db.flush()
        item, created = save_in(db, PROFILE["seed_name"], rows, "seed", audit=False)
        stamp_item, stamp_created = save_in(db, STAMP_SEED_NAME, stamp_rows, "seed", audit=False)
        return {
            "accounts": db.scalar(select(func.count()).select_from(Account)),
            "datasets": db.scalar(select(func.count()).select_from(Dataset)),
            "rows": len(item.rows), "checksum": item.checksum, "created": created,
            "stamp_rows": len(stamp_item.rows), "stamp_checksum": stamp_item.checksum,
            "stamp_created": stamp_created,
            "stamp_scene_ids": sorted({row["scene_id"] for row in stamp_item.rows}),
        }


if __name__ == "__main__":
    migrate(engine)
    print(json.dumps(seed(), ensure_ascii=False))
