import json

from eventscout.collectors.calendars import parse_page


def test_meetup_matches_photo_by_event_id_and_ignores_cancelled():
    item = {"name": "Python Meetup", "url": "https://www.meetup.com/py/events/123/",
            "location": {"address": {"addressLocality": "Hyderabad"}},
            "startDate": "2027-01-16T04:30:00.000Z", "eventStatus": "EventScheduled"}
    cache = {"Event:123": {"featuredEventPhoto": {"__ref": "Photo:1"}},
             "Photo:1": {"highResUrl": "https://example.org/cover.jpeg"}}
    page = {"props": {"pageProps": {"__APOLLO_STATE__": cache}}}
    rows = [item, dict(item, eventStatus="EventCancelled")]
    html = f'<script id="__NEXT_DATA__">{json.dumps(page)}</script>'
    html += f'<script type="application/ld+json">{json.dumps(rows)}</script>'
    event, = parse_page("meetup", html)
    assert event.city == "Hyderabad" and event.mode == "offline"
    assert event.poster_image_url == "https://example.org/cover.jpeg"
    assert event.categories == ["Meetup"]


def test_eventbrite_time_zone_and_unknown_price():
    item = {"name": "Python workshop", "url": "https://www.eventbrite.com/e/python",
            "is_online_event": True, "start_date": "2027-01-15", "start_time": "12:00",
            "timezone": "America/New_York"}
    rows = [item, dict(item, is_cancelled=True), dict(item, timezone="Invalid")]
    payload = {"search_data": {"events": {"results": rows}}}
    html = f"<script>window.__SERVER_DATA__ = {json.dumps(payload)};</script>"
    event, = parse_page("eventbrite", html)
    assert event.date_time.hour == 17 and event.is_free is None
    assert event.categories == ["Workshop"]


def test_local_conference_lasts_through_last_calendar_day():
    row = {"@type": "EducationEvent", "name": "QA Summit", "eventStatus": "EventScheduled",
           "eventAttendanceMode": "OfflineEventAttendanceMode", "startDate": "2027-01-30",
           "url": "https://dev.events/conferences/qa",
           "location": {"address": {"addressLocality": "Hyderabad"}}}
    html = f'<script type="application/ld+json">{json.dumps(row)}</script>'
    event, = parse_page("dev.events", html)
    assert event.end_date.isoformat() == "2027-01-30T23:59:59+05:30"
    assert event.categories == ["Conference"]
