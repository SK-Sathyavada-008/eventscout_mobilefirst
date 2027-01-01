"""Durable scheduled scraping with a single lease across API workers."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import ReturnDocument

from eventscout.database.seed_sources import PREDEFINED_SOURCES

KEY = {"_id": "scheduled_scrape"}
BUILTINS = {source["name"] for source in PREDEFINED_SOURCES}


def claim(collection, now):
    collection.update_one(KEY, {"$setOnInsert": {"due": now}}, upsert=True)
    return collection.find_one_and_update(
        {**KEY, "due": {"$lte": now}, "$or": [{"lease_until": {"$exists": False}},
                                               {"lease_until": {"$lte": now}}]},
        {"$set": {"lease_until": now + timedelta(minutes=30), "owner": uuid4().hex,
                  "started": now, "status": "running", "sources": []}},
        return_document=ReturnDocument.AFTER,
    )


def run_due(service, period):
    collection = service.event_db.get_collection().database["scrape_schedule"]
    now = datetime.now(timezone.utc)
    state = claim(collection, now)
    if not state:
        return
    ticket = {**KEY, "owner": state["owner"]}

    def progress(rows):
        if not collection.update_one(ticket, {"$set": {
            "sources": rows, "lease_until": datetime.now(timezone.utc) + timedelta(minutes=30)
        }}).matched_count:
            raise RuntimeError("Scrape lease lost")

    try:
        result = service.run_pipeline(progress=progress, notify=bool(state.get("completed")))
        if not result["dynamic_sources_executed"]:
            raise RuntimeError("No scheduled providers available")
        finish = datetime.now(timezone.utc)
        completed = {"started": now, "finished": finish, "sources": result["sources"],
                     "inserted": result["new_inserted"], "updated": result["existing_updated"]}
        updates = {"completed": completed, "status": "completed", "due": max(now + period, finish)}
        if state.get("completed"):
            updates["previous"] = state["completed"]
        if result["new_inserted"]:
            updates["last_addition"] = completed
        collection.update_one(ticket, {"$set": updates, "$unset": {"lease_until": "", "owner": ""}})
    except Exception:
        collection.update_one(ticket, {"$set": {"status": "failed",
                                               "due": datetime.now(timezone.utc) + timedelta(minutes=10)},
                                       "$unset": {"lease_until": "", "owner": ""}})
        raise


def status(db):
    row = db.get_collection().database["scrape_schedule"].find_one(KEY, {"_id": 0, "owner": 0}) or {}
    # Mongo returns naive UTC by default. Keep timestamps explicit in the public report.
    def serialize(value):
        if isinstance(value, datetime):
            return value.replace(tzinfo=timezone.utc).isoformat()
        if isinstance(value, list):
            return [serialize(item) for item in value]
        if isinstance(value, dict):
            return {key: serialize(item) for key, item in value.items()}
        return value

    sources = db.get_collection().database["sources"]
    registry = {s["name"]: {"status": s.get("status"), "last_attempt": s.get("last_scraped_at"),
                             "last_success": s.get("last_success_at"), "last_found": s.get("events_found_last_run")}
                for s in sources.find({"name": {"$in": sorted(BUILTINS)}},
                                      {"name": 1, "status": 1, "last_scraped_at": 1,
                                       "last_success_at": 1, "events_found_last_run": 1})}
    row["registry"] = {name: registry.get(name, {"status": "missing"}) for name in sorted(BUILTINS)}
    return serialize(row)
