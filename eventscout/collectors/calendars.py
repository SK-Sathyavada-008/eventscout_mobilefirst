"""Provider-specific public calendars. Missing schedule data is never estimated."""
import json
import logging
import re
from datetime import datetime, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from eventscout.models.event import Event
from eventscout.processors.normalizer import select_poster

LOG = logging.getLogger(__name__)
PAGES = {
    "meetup": {
        "meet": "https://www.meetup.com/find/?location=in--hyderabad&categoryId=546&source=EVENTS",
        "mtech": "https://www.meetup.com/find/?keywords=tech&location=in--hyderabad&eventType=inPerson",
        "mweb": "https://www.meetup.com/find/?location=in--hyderabad&categoryId=546&eventType=online",
        "mws": "https://www.meetup.com/find/?keywords=workshop&eventType=online&categoryId=546",
    },
    "eventbrite": {
        "ebr": "https://www.eventbrite.com/d/online/python-workshop/",
        "ebai": "https://www.eventbrite.com/d/online/ai-workshop/",
        "ebcloud": "https://www.eventbrite.com/d/online/cloud-computing-workshop/",
    },
    "dev.events": {
        "devhyd2": "https://dev.events/AS/IN/Hyderabad",
        "devon2": "https://dev.events/ON",
    },
}
TECH = re.compile(r"\b(ai|ml|genai|aws|devday|nutanix|iceberg|data|software|cloud|developer|engineering|dsa|python|coding|code|agents?|mcp|cybersecurity|programming|machine learning|devops|azure|javascript|linux|sql|api|claude)\b", re.I)
WORKSHOP = re.compile(r"\b(workshops?|bootcamp|hands.on|training|masterclass|tutorial|course)\b", re.I)


def listing(source, title, url, start, end, category, description, image, *,
            city=None, venue=None, host=None, mode="online", free=None):
    if not title.strip() or start.tzinfo is None or (end and (end.tzinfo is None or end < start)):
        return None
    host_name = urlparse(url).hostname or ""
    domain = {"meetup": "meetup.com", "eventbrite": "eventbrite.com", "dev.events": "dev.events"}[source]
    if not url.startswith("https://") or not (host_name == domain or host_name.endswith("." + domain)):
        return None
    place = venue or "Online"
    return Event(title=title.strip(), event_url=url, source=source, organizer=host or "See event page",
                 registration_url=url, date_time=start, start_date=start, end_date=end,
                 categories=[category], description=description, mode=mode, city=city,
                 country="India" if city else None, location=place, mode_location=place,
                 is_free=free, poster_image_url=select_poster(image, url))


def meetup(e, cache):
    url = e["url"]
    node = cache.get("Event:" + url.rstrip("/").split("/")[-1], {})
    title = e["name"]
    if not TECH.search(title) or re.search(r"team only|core team|induction|networking|founder night|ad spend", title, re.I):
        return None
    loc = e.get("location") or {}
    online = loc.get("@type") == "VirtualLocation"
    address = loc.get("address") or {}
    city = address.get("addressLocality")
    if not online and city not in ("Hyderabad", "Secunderabad"):
        return None
    place = None if online else ", ".join(filter(None, [loc.get("name"), city]))
    photo = cache.get((node.get("featuredEventPhoto") or {}).get("__ref"), {})
    start = datetime.fromisoformat(e["startDate"])
    end = datetime.fromisoformat(e["endDate"]) if e.get("endDate") else None
    return listing("meetup", title, url, start, end, "Workshop" if WORKSHOP.search(title) else "Meetup",
                   e.get("description"), photo.get("highResUrl"), host=(e.get("organizer") or {}).get("name"),
                   city=None if online else city, venue=place, mode="online" if online else "offline")


def eventbrite(e, cache):
    if not e.get("is_online_event") or e.get("is_cancelled") or e.get("is_protected_event") or e.get("hide_start_date"):
        return None
    title = e["name"]
    formats = [t.get("display_name", "") for t in e.get("tags", []) if t.get("prefix") == "EventbriteFormat"]
    if re.search(r"indoor garden|children.s book", title, re.I):
        return None
    if not TECH.search(title) or not WORKSHOP.search(" ".join([title, *formats])):
        return None
    zone = ZoneInfo(e["timezone"])

    def local_time(prefix):
        value = datetime.fromisoformat(e[prefix + "_date"] + "T" + e[prefix + "_time"])
        return value.replace(tzinfo=zone).astimezone(timezone.utc)

    end = local_time("end") if e.get("end_date") and e.get("end_time") and not e.get("hide_end_date") else None
    image = e.get("image") or {}
    return listing("eventbrite", title, e["url"], local_time("start"), end, "Workshop", e.get("summary"),
                   (image.get("original") or {}).get("url") or image.get("url"), free=e.get("is_free"))


def conference(e, cache):
    if e.get("@type") != "EducationEvent":
        return None
    city = ((e.get("location") or {}).get("address") or {}).get("addressLocality")
    online = "OnlineEvent" in e.get("eventAttendanceMode", "")
    if not online and city != "Hyderabad":
        return None
    mode = "online" if online else "hybrid" if "MixedEvent" in e["eventAttendanceMode"] else "offline"
    zone = ZoneInfo("Asia/Kolkata") if not online else timezone.utc
    start = datetime.fromisoformat(e["startDate"][:10]).replace(tzinfo=zone)
    end = datetime.fromisoformat((e.get("endDate") or e["startDate"])[:10]).replace(
        hour=23, minute=59, second=59, tzinfo=zone)
    title = e["name"]
    return listing("dev.events", title, e["url"], start, end,
                   "Workshop" if WORKSHOP.search(title) else "Conference",
                   e.get("description"), e.get("image"), city=None if online else city, mode=mode,
                   venue=None if online else "Hyderabad, India" + (" + Online" if mode == "hybrid" else ""))


def parse_page(source, html):
    soup = BeautifulSoup(html, "html.parser")
    cache = {}
    if source == "eventbrite":
        script = next(s.text for s in soup.select("script") if "window.__SERVER_DATA__ =" in s.text)
        payload = json.JSONDecoder().raw_decode(script.split("window.__SERVER_DATA__ =", 1)[1].lstrip())[0]
        rows = payload["search_data"]["events"]["results"]
    else:
        rows = []
        if source == "meetup" and soup.select_one("#__NEXT_DATA__"):
            cache = json.loads(soup.select_one("#__NEXT_DATA__").text)["props"]["pageProps"].get("__APOLLO_STATE__", {})
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.text)
                rows.extend(data if isinstance(data, list) else [data])
            except ValueError:
                continue
    parse = {"meetup": meetup, "eventbrite": eventbrite, "dev.events": conference}[source]
    for row in rows:
        if not isinstance(row, dict) or (source != "eventbrite" and not str(row.get("eventStatus")).endswith("EventScheduled")):
            continue
        try:
            event = parse(row, cache)
            if event:
                yield event
        except (KeyError, ValueError, TypeError, AttributeError):
            LOG.warning("Invalid %s listing skipped", source)


def collect_calendar(source, fetch=None):
    events = {}
    now = datetime.now(timezone.utc)
    for key, url in PAGES[source].items():
        try:
            if fetch:
                html = fetch(key)
            else:
                response = requests.get(url, timeout=20)
                response.raise_for_status()
                html = response.content
            for event in parse_page(source, html):
                if (event.end_date or event.date_time) > now:
                    events.setdefault(event.event_url, event)
        except (requests.RequestException, ValueError, KeyError, StopIteration):
            LOG.exception("Could not read %s", url)
    return list(events.values())
