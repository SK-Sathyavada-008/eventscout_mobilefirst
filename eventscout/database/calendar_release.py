"""Import verified schedules once and register the corresponding refresh jobs."""
import json
from datetime import datetime
from pathlib import Path

from eventscout.collectors.calendars import PAGES
from eventscout.collectors.hyderabad import SOURCES
from eventscout.database.seed_sources import PREDEFINED_SOURCES
from eventscout.database.source_db import SourceDatabase
from eventscout.models.event import Event


def install_calendars(db):
    install_batch(db, "community-calendars-20270101", "community_calendars.json", PAGES)
    install_batch(db, "hyderabad-20270101", "hyderabad_release.json", SOURCES)


def install_batch(db, name, filename, providers):
    releases = db.get_collection().database["event_releases"]
    key = {"_id": name}
    if releases.find_one(key):
        return
    path = Path(__file__).parents[1] / "data" / filename
    fresh = []
    for row in json.loads(path.read_text(encoding="utf8")):
        for field in ("date_time", "start_date", "end_date", "registration_deadline"):
            if row.get(field):
                row[field] = datetime.fromisoformat(row[field])
        if not db.is_expired(row["end_date"] or row["date_time"]):
            fresh.append(Event(**row))
    if fresh:
        db.upsert_events(fresh, insert_only=True)
        if name == "hyderabad-20270101":
            # Restore only generated-date records and fill missing Meetup images.
            collection = db.get_collection()
            for event in fresh:
                identity = {"source": event.source, "source_event_id": event.source_event_id}
                if event.source == "unstop":
                    collection.update_one({**identity, "quarantined_generated_date": True},
                                          {"$set": event.to_dict(), "$unset": {"quarantined_generated_date": ""}})
                if event.source == "meetup" and event.poster_image_url:
                    collection.update_one({**identity, "poster_image_url": None},
                                          {"$set": {"poster_image_url": event.poster_image_url,
                                                    "end_date": event.to_dict()["end_date"]}})

    sources = SourceDatabase()
    for source in PREDEFINED_SOURCES:
        if source["name"].lower() not in providers:
            continue
        existing = sources.find_duplicate_source(source["base_url"])
        if not existing:
            sources.create_source(url=source["base_url"], name=source["name"], status="ENABLED",
                                  event_list_url=source["event_list_url"], collection_strategy="HTML",
                                  created_by="system")
        elif existing["status"] in ("READY_FOR_REVIEW", "NEEDS_REDISCOVERY"):
            sources.update_source(existing["id"], {"status": "ENABLED", "enabled": True})
    releases.update_one(key, {"$set": {"imported": len(fresh)}}, upsert=True)
