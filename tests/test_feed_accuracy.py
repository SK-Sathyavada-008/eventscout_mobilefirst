from datetime import datetime, timezone

from eventscout.database.mongodb import EventDatabase
from eventscout.processors.normalizer import parse_datetime_flexible, select_poster


def test_unreadable_date_is_not_a_future_event():
    assert parse_datetime_flexible("Date TBA") is None
    assert EventDatabase.event_expired({"date_time": "TBA"})


def test_end_time_and_timezone_control_visibility():
    doc = {"date_time": "2027-01-01T09:00:00+05:30", "end_date": "2027-01-01T11:00:00+05:30"}
    assert not EventDatabase.event_expired(doc, datetime(2027, 1, 1, 5, tzinfo=timezone.utc))
    assert EventDatabase.event_expired(doc, datetime(2027, 1, 1, 5, 30, tzinfo=timezone.utc))


def test_uses_structured_poster_and_ignores_avatars():
    images = ["data:image/png;base64,AA", "/avatar.jpg", {"contentUrl": "/cover.jpg"}]
    assert select_poster(images, "https://example.org/event") == "https://example.org/cover.jpg"


def test_repair_only_matches_generated_dates():
    from eventscout.database.repair_generated_dates import generated_date
    doc = {"source": "unstop", "date_time": "2027-01-04T18:14:43.410862+00:00",
           "scraped_at": "2026-12-28T18:14:43.410898Z"}
    assert generated_date(doc)
    assert not generated_date(dict(doc, end_date="2027-01-06"))
    assert not generated_date(dict(doc, date_time="2027-01-04T18:00:00Z"))
    assert not generated_date(dict(doc, source="community"))
