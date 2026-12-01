from datetime import datetime, timezone


def utc(value: datetime | None):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def dataset_view(dataset, include_rows=False):
    item = {
        "id": dataset.id, "name": dataset.name, "count": len(dataset.rows),
        "checksum": dataset.checksum, "author": dataset.author, "created_at": utc(dataset.created_at),
    }
    if include_rows:
        item["rows"] = dataset.rows
    return item


def run_view(run, include_result=False):
    item = {
        "id": run.id, "dataset_id": run.dataset_id, "label": run.label, "parameter": run.parameter,
        "status": run.status, "error": run.error, "actor": run.actor,
        "created_at": utc(run.created_at), "started_at": utc(run.started_at),
        "finished_at": utc(run.finished_at),
    }
    if include_result:
        item["result"] = run.result
    return item


def review_view(review):
    return {
        "id": review.id, "run_id": review.run_id, "decision": review.decision,
        "samples": review.samples, "note": review.note, "reviewer": review.reviewer,
        "created_at": utc(review.created_at),
    }


def scene_view(scene):
    return {
        "id": scene.id, "dataset_id": scene.dataset_id, "label": scene.label,
        "scene_id": scene.scene_id, "parameter": scene.parameter, "status": scene.status,
        "error": scene.error, "actor": scene.actor, "attempts": scene.attempts,
        "created_at": utc(scene.created_at), "started_at": utc(scene.started_at),
        "finished_at": utc(scene.finished_at),
    }


def scene_detail_view(scene):
    item = scene_view(scene)
    item["result"] = scene.result
    return item


def scene_review_view(review):
    if review is None:
        return None
    return {
        "id": review.id, "scene_sync_id": review.scene_sync_id, "decision": review.decision,
        "samples": review.samples, "note": review.note, "reviewer": review.reviewer,
        "created_at": utc(review.created_at),
    }


def audit_view(event):
    return {"actor": event.actor, "action": event.action, "subject": event.subject, "created_at": utc(event.created_at)}
