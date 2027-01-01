"""
Scraper Service for EventScout.

Coordinates:
1. Dynamically querying the Source Registry for enabled sources.
2. Selecting and running generic collectors (HTML, REST API, GraphQL, Playwright, Meetup Adapter).
3. Isolating collector failures so broken sources do not crash the scheduler or other scrapers.
4. Normalizing, deduplicating, and technical-filtering events.
5. Synchronizing events with MongoDB and extracting newly discovered events.
6. Passing newly discovered events to NotificationService for user alerts and digests.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from eventscout.services.scrape_schedule import BUILTINS
from eventscout.collectors.factory import get_collector_for_source
from eventscout.database.mongodb import EventDatabase
from eventscout.database.source_db import SourceDatabase
from eventscout.filters.technical_filter import TechnicalEventFilter
from eventscout.models.event import Event
from eventscout.collectors.public_feeds import FEEDS, collect_feed
from eventscout.collectors.hyderabad import SOURCES, collect_local
from eventscout.collectors.calendars import PAGES, collect_calendar
from eventscout.processors.deduplicator import EventDeduplicator
from eventscout.processors.normalizer import EventNormalizer
from eventscout.scrapers.meetup_scraper import scrape_meetup_events
from eventscout.services.email_service import EmailService
from eventscout.services.notification_service import NotificationService
from eventscout.utils.logging_config import structured_logger

logger = logging.getLogger("EventScoutScraperService")


class ScraperService:
    """
    Coordinates dynamic scraper runs and handoff to the notification pipeline.
    """

    def __init__(
        self,
        notification_service: Optional[NotificationService] = None,
        email_service: Optional[EmailService] = None,
        source_db: Optional[SourceDatabase] = None,
        event_db: Optional[EventDatabase] = None,
    ):
        self.notification_service = notification_service or NotificationService()
        self.email_service = email_service or EmailService()
        self.source_db = source_db or SourceDatabase()
        self.event_db = event_db or EventDatabase()
        self.normalizer = EventNormalizer()
        self.tech_filter = TechnicalEventFilter()


    def run_pipeline(self, max_pages: int = 4, *, progress=None, notify=True, resume=()) -> Dict[str, Any]:
        """
        Executes the dynamic scraping pipeline:
        1. Find all sources where status = ENABLED
        2. For each source, instantiate generic collector & extract with Failure Isolation
        3. Normalize, filter, deduplicate, and upsert to MongoDB
        4. Update source health metrics
        5. Dispatch notifications for newly discovered events
        """
        logger.info("Starting automated dynamic scraper pipeline run (max_pages=%d)...", max_pages)

        all_new_events: List[Dict[str, Any]] = []
        total_active_events_count = 0
        total_new_count = 0
        total_updated_count = 0
        total_current_count = 0

        # Query enabled sources from Source Registry
        enabled_sources: List[Dict[str, Any]] = []
        try:
            enabled_sources = self.source_db.get_enabled_sources()
            if not enabled_sources:
                logger.info("No enabled sources found in registry. Checking seeder...")
                from eventscout.database.seed_sources import seed_predefined_sources
                seed_predefined_sources(self.source_db)
                enabled_sources = self.source_db.get_enabled_sources()

            logger.info("[SCHEDULER] Found %d enabled sources", len(enabled_sources))
        except Exception as e:
            logger.error("[SCHEDULER ERROR] Error retrieving enabled sources: %s", e)

        import time

        reports = list(resume)
        done = {r["source"] for r in reports if r["source"] in BUILTINS}
        total_new_count = sum(r["inserted"] for r in reports)
        total_updated_count = sum(r["updated"] for r in reports)
        direct = {*FEEDS, *SOURCES, *PAGES, "devpost", "devfolio", "foss united", "mlh"}
        # Fetch structured providers before the slower browser collectors.
        if progress:
            def priority(source):
                name = source.get("name", "").lower()
                if name in ("unstop", "devfolio"):
                    return 0
                return 1 if name in direct else 2
            enabled_sources.sort(key=priority)
        deduplicator = EventDeduplicator()
        # Scrape each enabled source with strict failure isolation
        for source in enabled_sources:
            source_id = source.get("id") or source.get("_id")
            source_name = source.get("name", "Unknown Source")
            if source_name in done:
                continue
            strategy = source.get("collection_strategy") or source.get("strategy", "PLAYWRIGHT")

            report = {"source": source_name if source_name in BUILTINS else "Other",
                      "status": "running", "found": 0, "inserted": 0, "updated": 0}
            report["bounded"] = strategy.lower() == "playwright" and source_name.lower() not in direct
            reports.append(report)
            if progress:
                progress(reports)
            start_t = time.time()
            structured_logger.log_event(
                event_tag="SCRAPE_STARTED",
                message=f"Starting collection for source {source_name}",
                source=source_name,
                extra={"strategy": strategy}
            )

            try:
                provider = source_name.strip().lower()
                if provider in ("mlh", "foss united"):
                    from eventscout.collectors.season_events import collect_foss, collect_mlh
                    normalized = collect_mlh() if provider == "mlh" else collect_foss()
                    # Devfolio and MLH often publish the same hackathon under different URLs.
                    if provider == "mlh":
                        existing = self.event_db.get_collection().find(
                            {"source": "devfolio"}, {"title": 1, "event_url": 1, "date_time": 1})
                        known = {(doc.get("title", "").casefold().strip(), str(doc.get("date_time", ""))[:10])
                                 for doc in existing}
                        normalized = [e for e in normalized if
                                      (e.title.casefold().strip(), e.date_time.date().isoformat()) not in known]
                elif provider == "devfolio":
                    from eventscout.collectors.devfolio import collect_devfolio
                    normalized = collect_devfolio()
                elif provider in FEEDS:
                    normalized = collect_feed(provider)
                elif provider in SOURCES:
                    normalized = collect_local(provider)
                elif provider in PAGES:
                    normalized = collect_calendar(provider)
                else:
                    if provider == "devpost":
                        from eventscout.collectors.devpost import collect_devpost
                        raw_items = collect_devpost(max_pages)
                    else:
                        if progress and provider == "t-hub":
                            from eventscout.collectors.html_collector import HtmlCollector
                            raw_items = HtmlCollector(source).collect(max_pages=max_pages)
                        elif progress and strategy.lower() == "playwright":
                            from eventscout.collectors.browser_job import bounded_collect
                            raw_items = bounded_collect(source, max_pages)
                        else:
                            collector = get_collector_for_source(source)
                            raw_items = collector.collect(max_pages=max_pages)
                    normalized = self.normalizer.normalize_batch(raw_items, source)

                # 4. Filter expired, duplicates, and non-technical
                tech_events = []
                for ev in normalized:
                    if EventDatabase.is_expired(ev.end_date or ev.date_time):
                        continue
                    if deduplicator.is_duplicate(ev):
                        continue
                    is_tech, matched_cats = self.tech_filter.classify(ev.title, ev.description or "", ev.organizer or source_name)
                    if is_tech or provider in direct:
                        ev.is_technical = True
                        if matched_cats and not ev.categories:
                            ev.categories = matched_cats
                        tech_events.append(ev)

                # 5. Upsert to MongoDB
                inserted = 0
                updated = 0
                if progress:
                    progress(reports)
                if tech_events:
                    metrics = self.event_db.upsert_events(tech_events)
                    report["inserted_ids"] = metrics.get("new_event_ids", [])
                    inserted = metrics.get("new_inserted", 0)
                    updated = metrics.get("existing_updated", 0)
                    total_active_events_count += len(tech_events)
                    total_new_count += inserted
                    total_updated_count += updated
                    total_current_count += metrics.get("already_current", 0)
                    all_new_events.extend(metrics.get("new_events", []))

                    if inserted > 0:
                        structured_logger.log_event(
                            event_tag="EVENT_INSERTED",
                            message=f"Inserted {inserted} new events for {source_name}",
                            source=source_name,
                            events_inserted=inserted,
                        )

                report.update(status="ok" if tech_events else "empty", found=len(tech_events),
                              inserted=inserted, updated=updated, parsed=len(normalized))
                # 6. Record source health on success
                duration = time.time() - start_t
                self.source_db.update_source_health(
                    source_id,
                    success=True,
                    events_count=len(tech_events)
                )
                structured_logger.log_event(
                    event_tag="SCRAPE_COMPLETED",
                    message=f"Successfully scraped {len(tech_events)} events from {source_name}",
                    source=source_name,
                    duration=duration,
                    events_found=len(tech_events),
                    events_inserted=inserted,
                    events_updated=updated,
                )
                logger.info("[SOURCE] %s → %d events → success (%.2fs)", source_name, len(tech_events), duration)

            except Exception as source_err:
                report.update(status="failed", error=type(source_err).__name__)
                http_status = getattr(getattr(source_err, "response", None), "status_code", None)
                if http_status:
                    report["http_status"] = http_status
                # Failure Isolation: Log error and update health, DO NOT break scheduler loop
                duration = time.time() - start_t
                logger.error("[SOURCE] %s ❌ error: %s", source_name, source_err, exc_info=True)
                self.source_db.update_source_health(
                    source_id,
                    success=False,
                    error_msg=str(source_err)
                )
                structured_logger.log_event(
                    event_tag="SCRAPE_FAILED",
                    message=f"Failed to scrape {source_name}: {str(source_err)}",
                    level=logging.ERROR,
                    source=source_name,
                    duration=duration,
                    errors=str(source_err)
                )

            report["finished"] = datetime.now(timezone.utc).isoformat()
            report["seconds"] = round(time.time() - start_t, 1)
            if progress:
                progress(reports)

        # Dispatch notifications & once-a-day instant email alerts for newly discovered events
        notifs_dispatched = 0
        emails_dispatched = 0
        if all_new_events and notify:
            logger.info("Found %d newly discovered events across all sources. Dispatching notifications...", len(all_new_events))
            try:
                notifs_dispatched = self.notification_service.dispatch_new_event_notifications(all_new_events)
            except Exception as notif_err:
                logger.error("Error dispatching in-app notifications: %s", notif_err)

            try:
                emails_dispatched = self.email_service.dispatch_daily_event_alerts(all_new_events)
            except Exception as email_err:
                logger.error("Error dispatching instant daily email alerts: %s", email_err)
        else:
            logger.info("No newly discovered events in this cycle. Skipping notification dispatch.")

        summary = {
            "sources": reports,
            "total_active_events": total_active_events_count,
            "new_inserted": total_new_count,
            "existing_updated": total_updated_count,
            "already_current": total_current_count,
            "notifications_dispatched": notifs_dispatched,
            "emails_dispatched": emails_dispatched,
            "dynamic_sources_executed": len(enabled_sources),
        }
        return summary
