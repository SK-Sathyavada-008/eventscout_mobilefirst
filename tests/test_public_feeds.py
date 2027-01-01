from datetime import datetime, timezone
from eventscout.collectors.public_feeds import aws, rss, sprint, reactor, earth


def test_registration_is_not_event():
    assert sprint("Registration phase 8 December – 31 January 2027") is None
    _, start, end = sprint("Build sprint 15 February – 14 March 2027")
    assert start.day == 15 and end.month == 3 and end.hour == 23


def test_aws_visibility():
    row = dict(eventId="example", title="Cloud workshop", status="PUBLISHED", privacy="PUBLIC",
               eventType="VIRTUAL", startTime=1800000000000, endTime=1800003600000)
    event, = aws({"entityInfoWithMetadataList": [row, dict(row, privacy="PRIVATE")]})
    assert event.date_time.timestamp() == 1800000000 and event.mode == "online"


def test_feed_dates():
    event, = rss(b"<rss><channel><item><title>AI</title><link>https://dev.events/conferences/ai</link>"
                 b"<pubDate>2021</pubDate><description>AI is happening on May 20, 2027, Online."
                 b"</description></item></channel></rss>")
    assert event.date_time == datetime(2027, 5, 20, tzinfo=timezone.utc)
    assert list(reactor({"items": [{"isSeries": True}, {"isTestEvent": True}]})) == []
    assert list(earth({"response": [{"status": "CLOSED"}]})) == []
