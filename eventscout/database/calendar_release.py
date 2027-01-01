"""Import verified schedules once and register the corresponding refresh jobs."""
import json
from datetime import datetime
from pathlib import Path

from eventscout.collectors.calendars import PAGES
from eventscout.database.seed_sources import PREDEFINED_SOURCES
from eventscout.database.source_db import SourceDatabase
from eventscout.models.event import Event


def install_calendars(db):
    releases = db.get_collection().database["event_releases"]
    key = {"_id": "community-calendars-20270101"}
    if releases.find_one(key):
        return
    path = Path(__file__).parents[1] / "data" / "community_calendars.json"
    fresh = []
    for row in json.loads(path.read_text(encoding="utf8")):
        for field in ("date_time", "start_date", "end_date"):
            if row.get(field):
                row[field] = datetime.fromisoformat(row[field])
        if not db.is_expired(row["end_date"] or row["date_time"]):
            fresh.append(Event(**row))
    if fresh:
        db.upsert_events(fresh, insert_only=True)

    sources = SourceDatabase()
    for source in PREDEFINED_SOURCES:
        if source["name"].lower() not in PAGES:
            continue
        existing = sources.find_duplicate_source(source["base_url"])
        if not existing:
            sources.create_source(url=source["base_url"], name=source["name"], status="ENABLED",
                                  event_list_url=source["event_list_url"], collection_strategy="HTML",
                                  created_by="system")
        elif existing["status"] in ("READY_FOR_REVIEW", "NEEDS_REDISCOVERY"):
            sources.update_source(existing["id"], {"status": "ENABLED", "enabled": True})
    releases.update_one(key, {"$set": {"imported": len(fresh)}}, upsert=True)
