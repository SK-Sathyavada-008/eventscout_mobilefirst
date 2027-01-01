import json
from datetime import datetime

from eventscout.collectors.calendars import meetup_detail
from eventscout.collectors.hyderabad import gdg_chapter, iit_events, unstop_events
from eventscout.models.event import Event


def markup(obj):
    return f'<script type="application/ld+json">{json.dumps(obj)}</script>'


def test_gdg_only_follows_upcoming_chapter_entries():
    url = "https://gdg.community.dev/events/details/local-workshop/"
    data = {"upcomingEvents": {"results": [{"url": url}]}, "pastEvents": {"results": [{"url": "past"}]}}
    props = {"chapterData": {"title": "GDG Hyderabad"}, "prerenderData": data}
    html = '<script id="__NEXT_DATA__">' + json.dumps({"props": {"pageProps": props}}) + "</script>"
    detail = {"@type": "Event", "name": "AI workshop", "eventStatus": "EventScheduled",
              "startDate": "2027-01-08T10:00:00+05:30", "endDate": "2027-01-08T16:00:00+05:30",
              "location": {"address": {"addressLocality": "Hyderabad"}}}
    event, = gdg_chapter(html, {url: markup(detail)}.__getitem__)
    assert event.categories == ["Workshop"] and event.end_date.hour == 16


def test_unstop_requires_explicit_local_event_schedule():
    row = {"@type": "Event", "name": "Hackathon", "url": "/hackathons/hyderabad-test-123",
           "location": {"@type": "Place", "name": "Hyderabad"}, "eventStatus": "EventScheduled",
           "startDate": "2027-01-22", "endDate": "2027-01-23"}
    event, = unstop_events(markup({"@graph": [row, dict(row, endDate=None), dict(row, location={})]}))
    assert event.end_date.day == 23 and event.city == "Hyderabad"


def test_meetup_requires_matching_detail_before_using_social_image():
    url = "https://www.meetup.com/group/events/123/"
    start = "2027-01-01T16:00:00+05:30"
    event = Event("AWS Connect", url, datetime.fromisoformat(start), "AWS")
    image = "https://secure.meetupstatic.com/photos/event/600_1.jpeg"
    meta = f'<meta property="og:image" content="{image}">'
    row = {"@type": "Event", "startDate": start, "endDate": "2027-01-01T18:00:00+05:30",
           "url": url, "eventStatus": "EventScheduled"}
    meetup_detail(event, meta + markup(dict(row, url="https://example.org/")))
    assert not event.poster_image_url
    meetup_detail(event, meta + markup(row))
    assert event.poster_image_url == image and event.end_date.hour == 18


def test_iit_ignores_nonlocal_workshop():
    template = '<div class="price-item"><h4>{}</h4>04 - 06 January 2027<a href="https://mae.iith.ac.in/">View Details</a></div>'
    event, = iit_events(template.format("NAPC 2027") + template.format("LPAW 2027"))
    assert event.date_time.day == 4 and event.end_date.day == 6
