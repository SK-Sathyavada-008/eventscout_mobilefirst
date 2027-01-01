from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from eventscout.collectors.unstop import ROOT, collect_unstop, schedule
from eventscout.services.scrape_schedule import run_due


def test_discovery_reads_detail_not_countdown():
    link = "https://unstop.com/hackathons/new-event-909090"
    pages = {ROOT: f'<a href="{link}">2 days left</a>',
             link + "/amp": f'<link rel="canonical" href="{link}"><h1>AI Jam</h1><h2>Local Club</h2>'
             'Kickoff Call: Saturday, 9 January 2027, 11:00 AM IST (online).'}
    event, = collect_unstop(pages.__getitem__, datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert event.event_url == link and event.date_time.isoformat() == "2027-01-09T11:00:00+05:30"
    assert not collect_unstop(pages.__getitem__, datetime(2027, 1, 10, tzinfo=timezone.utc))
    assert schedule("Registration closes on 10 January 2027 at 11 AM") is None


def test_unstop_explicit_window():
    start, end, place = schedule("Online. Dates in Indian Time: 16 January 2027, 11:00 AM: "
                                  "The contest starts. 28 January 2027, 11:59 PM: The contest ends.")
    assert (start.day, end.day, end.hour, place) == (16, 28, 23, "Online")


def test_due_run_claimed_once_and_persisted():
    service = MagicMock()
    col = service.event_db.get_collection.return_value.database.__getitem__.return_value
    col.find_one_and_update.side_effect = [{"owner": "worker"}, None]
    service.run_pipeline.return_value = {"dynamic_sources_executed": 1, "sources": [],
                                         "new_inserted": 2, "existing_updated": 0}
    for _ in range(2):
        run_due(service, timedelta(hours=6))
    assert service.run_pipeline.call_count == 1
    assert service.run_pipeline.call_args.kwargs["notify"] is False
    final = col.update_one.call_args_list[1].args[1]["$set"]
    assert final["completed"]["inserted"] == 2
    assert final["due"] - final["completed"]["started"] == timedelta(hours=6)
    assert "lease_until" in str(col.find_one_and_update.call_args.args[0])


def test_resume_skips_completed_providers_and_moves_past_interrupted_browser():
    service = MagicMock()
    col = service.event_db.get_collection.return_value.database.__getitem__.return_value
    first = {"source": "Unstop", "status": "ok", "inserted": 2, "updated": 1}
    hung = {"source": "MLH", "status": "running", "bounded": True, "inserted": 0, "updated": 0}
    col.find_one_and_update.return_value = {"owner": "new", "sources": [first, hung]}
    service.run_pipeline.return_value = {"dynamic_sources_executed": 3, "sources": [],
                                         "new_inserted": 2, "existing_updated": 1}
    run_due(service, timedelta(hours=6))
    resume = service.run_pipeline.call_args.kwargs["resume"]
    assert resume[0] == first and resume[1]["error"] == "Interrupted"
