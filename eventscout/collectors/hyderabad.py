"""Hyderabad chapter calendars and organizer pages. Use event dates, never post dates."""
import json
from html import unescape
import logging
import re
from datetime import datetime, time, timezone
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from eventscout.models.event import Event
from eventscout.processors.normalizer import select_poster

IST = ZoneInfo("Asia/Kolkata")
LOG = logging.getLogger(__name__)
GDG = "google developer groups"
IIT = "iit hyderabad"
LOCAL = "hyderabad communities"
SOURCES = {
    "google developer groups": {
        "gdgnew": "https://gdg.community.dev/gdg-hyderabad/",
        "gdgc": "https://gdg.community.dev/gdg-cloud-hyderabad/",
        "camp0": "https://gdg.community.dev/gdg-on-campus-vidya-jyothi-institute-of-technology-aziznagar-india/",
        "camp1": "https://gdg.community.dev/gdg-on-campus-cmr-institute-of-technology-hyderabad-india/",
        "camp2": "https://gdg.community.dev/gdg-on-campus-hyderabad-institute-of-technology-and-management-hyderabad-india/",
        "camp3": "https://gdg.community.dev/gdg-on-campus-gokaraju-rangaraju-institute-of-engineering-technology-hyderabad-india/",
        "camp4": "https://gdg.community.dev/gdg-on-campus-icfai-foundation-for-higher-education-hyderabad-india/",
        "hydgd": "https://gdg.community.dev/gdg-on-campus-anurag-university-hyderabad-india/"
    },
    "iit hyderabad": {
        "cce": "https://cce.iith.ac.in/index.html"
    },
    "hyderabad communities": {
        "hyseab": "https://hyseaevents.zohobackstage.in/HASA2027",
        "telai": "https://events.eletsonline.com/opendata-ai-summit/",
        "nvision": "https://nvisionx.elan.org.in/",
        "confq": "https://confq.com/"
    },
    "unstop": {
        "unhyd": "https://unstop.com/hackathons?location=Hyderabad"
    }
}


def fetch_page(url):
    response = requests.get(url, timeout=15)
    response.raise_for_status()
    return response.content


def structured(html):
    for tag in BeautifulSoup(html, "html.parser").select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.text)
        except ValueError:
            continue
        rows = data if isinstance(data, list) else data.get("@graph", [data])
        for row in rows:
            if isinstance(row, dict) and row.get("startDate") and "Event" in str(row.get("@type")):
                yield row


def date(value, last=False):
    dt = datetime.fromisoformat(value)
    if len(value) == 10 and last:
        dt = datetime.combine(dt.date(), time(23, 59, 59))
    return dt if dt.tzinfo else dt.replace(tzinfo=IST)


def local_event(source, url, title, start, end, host, venue, category, description=None, image=None):
    if not url.startswith("https://") or not title or (end and end < start):
        return None
    return Event(title=unescape(title.strip()), source=source, event_url=url, registration_url=url,
                 date_time=start, start_date=start, end_date=end, organizer=host,
                 mode="offline", mode_location=venue, city="Hyderabad", location=venue, country="India",
                 categories=[category], description=description, is_free=None,
                 poster_image_url=select_poster(image, url))


def gdg_chapter(html, fetch):
    tag = BeautifulSoup(html, "html.parser").select_one("#__NEXT_DATA__")
    props = json.loads(tag.text)["props"]["pageProps"]
    chapter = props["chapterData"].get("title") or "Google Developer Groups"
    for item in props["prerenderData"]["upcomingEvents"]["results"]:
        url = urljoin("https://gdg.community.dev/", item["url"])
        if not url.startswith("https://gdg.community.dev/events/details/"):
            continue
        try:
            for row in structured(fetch(url)):
                if not str(row.get("eventStatus")).endswith("EventScheduled"):
                    continue
                loc = row.get("location") or {}
                if not isinstance(loc, dict):
                    continue
                city = (loc.get("address") or {}).get("addressLocality")
                if city not in ("Hyderabad", "Aziznagar", "Secunderabad"):
                    continue
                title = row["name"]
                category = ("Workshop" if re.search("workshop|study jam|bootcamp", title, re.I)
                            else "Hackathon" if "hackathon" in title.lower()
                            else "Conference" if item.get("is_conference") else "Meetup")
                event = local_event("gdg", url, title, date(row["startDate"]),
                                    date(row["endDate"], True) if row.get("endDate") else None,
                                    chapter, f"{loc.get('name') or chapter}, {city}", category,
                                    item.get("description_short"), row.get("image") or item.get("cropped_banner_url"))
                if event and item.get("event_type_title") == "Free registration":
                    event.is_free = True
                yield event
        except (ValueError, KeyError, requests.RequestException):
            LOG.warning("GDG detail unavailable: %s", url)


def iit_events(html):
    # Only use the continuing education calendar. The news page lists publication dates.
    for card in BeautifulSoup(html, "html.parser").select(".price-item"):
        link, heading = card.select_one("a[href]"), card.select_one("h4")
        if not link or not heading:
            continue
        title = heading.get_text(strip=True)
        url = link["href"].strip()
        if not url.startswith("https://") or not re.search(
            r"NAPC|NSRP|Innovation Day and RISE|structural steel|powder metallurgy", title, re.I
        ):
            continue
        text = " ".join(card.stripped_strings)[len(title):].strip()
        match = re.match(r"(\d{1,2})(?:\s+([A-Za-z]+))?\s*(?:-|–|to)\s*(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text)
        if match:
            first, month, last, last_month, year = match.groups()
            month = month or last_month
        else:
            match = re.match(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text)
            if not match:
                continue
            first, month, year = match.groups()
            last, last_month = first, month
        start = datetime.strptime(f"{first} {month[:3]} {year}", "%d %b %Y").replace(tzinfo=IST)
        end = datetime.strptime(f"{last} {last_month[:3]} {year}", "%d %b %Y").replace(tzinfo=IST, hour=23, minute=59, second=59)
        title = title.replace("NAPC ", "National Aerospace Propulsion Conference ").replace(
            "NSRP ", "National Symposium on Radiation and Photochemistry ")
        if "Innovation Day and RISE" in title and year == "2027":
            url = "https://iith.ac.in/events/2027/01/09/RISE/"
        yield local_event("iit_hyderabad", url, title, start, end, "IIT Hyderabad",
                          "IIT Hyderabad, Kandi", "Conference")


def organizer_events(html, key, url):
    hosts = {"hyseab": "HYSEA", "telai": "Government of Telangana", "nvision": "Elan & nVision, IIT Hyderabad"}
    if key == "confq":
        text = " ".join(BeautifulSoup(html, "html.parser").stripped_strings)
        match = re.search(r"(\d{1,2} [A-Za-z]+ 20\d\d)\s+Hyderabad, in person", text)
        if match:
            day = datetime.strptime(match[1], "%d %B %Y").date().isoformat()
            yield local_event("confq", url, "ConfQ – QE for AI: Engineering Trust in Agentic Systems",
                              date(day), date(day, True), "ConfQ", "Hyderabad", "Conference")
        return
    for row in structured(html):
        if any(x in str(row.get("eventStatus")) for x in ("Cancelled", "Postponed")):
            continue
        loc = row.get("location") or {}
        if "hyderabad" not in str(loc).lower() and "hyderabad" not in str(row.get("description")).lower():
            continue
        venue = loc.get("name", "") if isinstance(loc, dict) else ""
        if key == "nvision":
            venue = "IIT Hyderabad, Kandi"
        yield local_event("hyderabad_communities", url, row["name"], date(row["startDate"]),
                          date(row.get("endDate") or row["startDate"], True), hosts[key],
                          venue if "Hyderabad" in venue else (venue + ", " if venue else "") + "Hyderabad", "Conference",
                          image=row.get("image"))


def unstop_events(html):
    # Search cards frequently expose only registration deadlines. Require a dated
    # in-person Event object and a Hyderabad address rather than guessing.
    for row in structured(html):
        loc = row.get("location") or {}
        url = urljoin("https://unstop.com/", row.get("url") or "")
        if not re.match(r"https://(?:www\.)?unstop\.com/hackathons/[^/]+-\d+/?$", url):
            continue
        if not isinstance(loc, dict) or "hyderabad" not in str(loc).lower() or loc.get("@type") != "Place":
            continue
        if not row.get("endDate") or not str(row.get("eventStatus")).endswith("EventScheduled"):
            continue
        host = (row.get("organizer") or {}).get("name") or "See organizer page"
        yield local_event("unstop", url, row["name"], date(row["startDate"]), date(row["endDate"], True),
                          host, loc.get("name") or "Hyderabad", "Hackathon", image=row.get("image"))


def collect_local(provider, fetch=fetch_page):
    found = {}
    loaded = 0
    for key, url in SOURCES[provider].items():
        try:
            html = fetch(url)
            loaded += 1
            if provider == GDG:
                rows = gdg_chapter(html, fetch)
            elif provider == IIT:
                rows = iit_events(html)
            elif provider == "unstop":
                rows = list(unstop_events(html))
                seen = {event.event_url for event in rows if event}
                for anchor in BeautifulSoup(html, "html.parser").select('a[href*="/hackathons/"]'):
                    detail = urljoin(url, anchor["href"]).split("?")[0]
                    if not re.fullmatch(r"https://unstop.com/hackathons/[a-zA-Z0-9-]+-\d+/?", detail):
                        continue
                    if detail in seen or "hyderabad" not in (detail + anchor.get_text()).lower():
                        continue
                    seen.add(detail)
                    try:
                        rows.extend(unstop_events(fetch(detail)))
                    except requests.RequestException:
                        LOG.warning("Unstop detail unavailable: %s", detail)
                    if len(seen) >= 20:
                        break
            else:
                rows = organizer_events(html, key, url)
            for event in rows:
                if event and (event.end_date or event.date_time) > datetime.now(timezone.utc):
                    found.setdefault(event.event_url, event)
        except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError):
            LOG.warning("Unavailable calendar: %s", url)
    if not loaded:
        raise RuntimeError(f"No reachable calendar for {provider}")
    return list(found.values())
