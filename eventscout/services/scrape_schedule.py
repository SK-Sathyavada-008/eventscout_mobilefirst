"""Durable scheduled scraping with a single lease across API workers."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import ReturnDocument

from eventscout.database.seed_sources import PREDEFINED_SOURCES

KEY = {"_id": "scheduled_scrape"}
BUILTINS = {source["name"] for source in PREDEFINED_SOURCES}


REVISION = 2
REFRESH = {"AWS Community", "Hack2Skill", "Microsoft Reactor", "HackerEarth", "dev.events", "IIIT Hyderabad", "T-Hub"}


def claim(collection, now):
    collection.update_one(KEY, {"$setOnInsert": {"due": now}}, upsert=True)
    # Recover interrupted jobs, including leases created before per-source timeouts.
    stale = now - timedelta(minutes=4)
    return collection.find_one_and_update(
        {**KEY, "$and": [
            {"$or": [{"due": {"$lte": now}}, {"completed": {"$exists": True}, "calendar_revision": {"$ne": REVISION}}]},
            {"$or": [{"lease_until": {"$exists": False}},
                                               {"lease_until": {"$lte": now}},
                                               {"status": "running", "heartbeat": {"$lt": stale}},
                                               {"status": "running", "heartbeat": {"$exists": False},
                                                "started": {"$lt": stale}}]},
        ]},
        {"$set": {"lease_until": now + timedelta(minutes=4), "owner": uuid4().hex,
                  "started": now, "status": "running", "heartbeat": now}},
        return_document=ReturnDocument.AFTER,
    )


def run_due(service, period):
    collection = service.event_db.get_collection().database["scrape_schedule"]
    now = datetime.now(timezone.utc)
    state = claim(collection, now)
    if not state:
        return
    ticket = {**KEY, "owner": state["owner"]}

    # A new parser revision can run ahead of its regular due time, without
    # restarting the six-hour clock or repeating unrelated providers.
    due = state.get("due", now).replace(tzinfo=timezone.utc)
    retry = due > now and state.get("calendar_revision") != REVISION
    previous_run = state.get("completed")
    prior = state.get("sources", [])
    if retry:
        refresh = REFRESH if state.get("calendar_revision") else REFRESH | {"MLH", "FOSS United"}
        prior = [r for r in prior if r["source"] not in refresh]
    elif previous_run and previous_run["sources"] == prior:
        prior = []
    resume = [r for r in prior if r["status"] in ("ok", "empty") or r.get("error") == "Interrupted"]
    if retry:
        resume = list(prior)
    for row in prior:
        if row["status"] == "running" and row.get("bounded"):
            resume.append({**row, "status": "failed", "error": "Interrupted", "finished": now.isoformat()})

    started = state.get("cycle_start", now) if prior else now

    def progress(rows):
        if not collection.update_one(ticket, {"$set": {
            "sources": rows, "cycle_start": started, "heartbeat": datetime.now(timezone.utc), "lease_until": datetime.now(timezone.utc) + timedelta(minutes=4)
        }}).matched_count:
            raise RuntimeError("Scrape lease lost")

    try:
        result = service.run_pipeline(progress=progress, notify=bool(previous_run) and not retry, resume=resume)
        if not result["dynamic_sources_executed"]:
            raise RuntimeError("No scheduled providers available")
        finish = datetime.now(timezone.utc)
        completed = {"started": started, "finished": finish, "sources": result["sources"],
                     "inserted": result["new_inserted"], "updated": result["existing_updated"]}
        updates = {"calendar_revision": REVISION, "completed": completed, "status": "completed", "due": max(now + period, finish)}
        # Anchor regular runs to the original slot even after a delayed cold start.
        if not retry and "due" in state:
            while due <= finish:
                due += period
            updates["due"] = due
        if retry:
            updates["due"] = due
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
