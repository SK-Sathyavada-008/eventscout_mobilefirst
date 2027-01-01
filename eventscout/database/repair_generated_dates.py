"""One-time release repair. Preserve event IDs and original documents for rollback."""
import json
from datetime import datetime
from pathlib import Path

from eventscout.models.event import Event


def generated_date(doc):
    if doc.get("source") not in {"unstop", "hack2skill", "eventbrite"} or doc.get("end_date"):
        return False
    try:
        start = datetime.fromisoformat(doc["date_time"])
        scraped = datetime.fromisoformat(doc["scraped_at"])
        return (doc.get("start_date") in (None, doc["date_time"])
                and abs((start - scraped).total_seconds() - 604800) < 1)
    except (KeyError, ValueError, TypeError):
        return False


def repair(db):
    events = db.get_collection()
    archive = events.database["event_date_backup_20270101"]
    if archive.find_one({"_id": "completed"}):
        return
    path = Path(__file__).parents[1] / "data" / "devpost_release.json"
    rows = json.loads(path.read_text(encoding="utf8"))
    fresh = []
    for row in rows:
        for key in ("date_time", "start_date", "end_date", "submission_deadline"):
            row[key] = datetime.fromisoformat(row[key])
        if not db.is_expired(row["end_date"]):
            fresh.append(Event(**row))
    if not fresh:
        return
    db.upsert_events(fresh, insert_only=True)
    candidates = events.find({"source": {"$in": ["unstop", "hack2skill", "eventbrite"]},
                              "end_date": None, "quarantined_generated_date": {"$ne": True}})
    for doc in candidates:
        if generated_date(doc) and not db.is_expired(doc["date_time"]):
            archive.update_one({"_id": doc["_id"]}, {"$setOnInsert": doc}, upsert=True)
            snapshot = {key: doc.get(key) for key in ("_id", "date_time", "scraped_at", "end_date", "start_date")}
            events.update_one(snapshot, {"$set": {"quarantined_generated_date": True}})
    archive.update_one({"_id": "completed"}, {"$set": {"completed": True}}, upsert=True)
