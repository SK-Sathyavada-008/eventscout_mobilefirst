"""Parse the current MLH season and FOSS United calendar."""
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from eventscout.collectors.hyderabad import IST, fetch_page
from eventscout.models.event import Event
from eventscout.processors.normalizer import select_poster


def collect_mlh(fetch=fetch_page):
    year = datetime.now(timezone.utc).year
    soup = BeautifulSoup(fetch(f"https://www.mlh.com/seasons/{year}/events"), "html.parser")
    script = next((t for t in soup.select("script") if '"upcomingEvents":' in t.text), None)
    if not script:
        raise ValueError("Missing MLH season data")
    events = []
    for item in json.loads(script.text)["props"]["upcomingEvents"]:
        if not item.get("startsAt") or not item.get("endsAt") or item.get("status") == "cancelled":
            continue
        start = datetime.fromisoformat(item["startsAt"])
        end = datetime.fromisoformat(item["endsAt"])
        if not start.tzinfo or not end.tzinfo or end <= start or end <= datetime.now(timezone.utc):
            continue
        venue = item.get("venueAddress") or {}
        website = item.get("websiteUrl") or ""
        url = website if website.startswith("https://") else urljoin("https://www.mlh.com", item["url"])
        online = item["formatType"] in ("digital", "virtual", "online")
        location = "Online" if online else item.get("location") or "In person"
        events.append(Event(title=item["name"], source="mlh", organizer="Major League Hacking",
                            event_url=url, registration_url=url, date_time=start, start_date=start,
                            end_date=end, categories=["Hackathon"], is_free=None,
                            mode="online" if online else "offline", location=location, mode_location=location,
                            city=venue.get("city"), country=venue.get("country"),
                            poster_image_url=select_poster(item.get("backgroundUrl"), url)))
    return events


def foss_dates(text):
    parts = re.split(r"\s+[–-]\s+", " ".join(text.split()))
    if len(parts) == 1 and ":" in text:
        return datetime.strptime(text.strip(), "%d %b %Y %I:%M %p").replace(tzinfo=IST), None
    end = datetime.strptime(parts[-1], "%d %b %Y").replace(tzinfo=IST, hour=23, minute=59, second=59)
    start_parts = parts[0].split()
    start_parts.extend(parts[-1].split()[len(start_parts):])
    start = datetime.strptime(" ".join(start_parts), "%d %b %Y").replace(tzinfo=IST)
    if start > end and len(parts[0].split()) < 3:
        start = start.replace(year=end.year - 1)
    return start, end


def collect_foss(fetch=fetch_page):
    base = "https://fossunited.org/events"
    soup = BeautifulSoup(fetch(base), "html.parser")
    events = []
    for card in soup.select("a.v3-event-card[href]"):
        def field(suffix):
            element = card.select_one(".v3-event-card__" + suffix)
            return " ".join(element.stripped_strings) if element else ""
        title, location = field("title"), field("meta-loc")
        url = urljoin(base, card["href"])
        if not title or not location or not url.startswith("https://"):
            continue
        try:
            start, end = foss_dates(field("meta-date"))
        except ValueError:
            continue
        if (end or start) <= datetime.now(timezone.utc):
            continue
        category = "Meetup" if "meetup" in title.lower() else "Hackathon" if "code" in title.lower() else "Conference"
        image = card.select_one("img.v3-event-card__banner")
        online = location.lower() == "online"
        events.append(Event(title=title, source="foss_united", organizer="FOSS United", event_url=url,
                            registration_url=url, date_time=start, start_date=start, end_date=end,
                            location=location, mode_location=location, mode="online" if online else "offline",
                            country=None if online else "India", is_free=None, categories=[category],
                            poster_image_url=select_poster(image.get("src") if image else None, base)))
    return events
