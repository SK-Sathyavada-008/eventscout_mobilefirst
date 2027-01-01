"""Discover Unstop opportunities through public, server-rendered listing pages."""
import re
from datetime import datetime, timezone
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from eventscout.collectors.hyderabad import IST, fetch_page, unstop_events
from eventscout.models.event import Event
from eventscout.processors.normalizer import select_poster

ROOT = "https://unstop.com/hackathons/amp"
DETAIL = re.compile(r"https://unstop\.com/hackathons/[\w-]+-(\d+)/?")
DAY = r"(\d{1,2})\s+([A-Za-z]+),?\s+(20\d\d)"
CLOCK = DAY + r",?\s+(\d{1,2}:\d{2}\s*[AP]M)"


def links(soup):
    for tag in soup.select("a[href]"):
        url = urljoin(ROOT, tag["href"]).split("?")[0].rstrip("/")
        match = DETAIL.fullmatch(url)
        if match:
            yield match[1], url


def moment(parts):
    day, month, year, *clock = parts
    stamp = datetime.strptime(f"{day} {month[:3]} {year}", "%d %b %Y").replace(tzinfo=IST)
    if clock:
        hour = datetime.strptime(clock[0].replace(" ", ""), "%I:%M%p")
        stamp = stamp.replace(hour=hour.hour, minute=hour.minute)
    return stamp


def schedule(text):
    """Return the actual contest window or explicitly dated in-person final."""
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text, flags=re.I)
    if re.search(r"\bonline\b", text, re.I):
        kick = re.search(r"kickoff(?: call)?\s*:\s*(?:[A-Za-z]+,\s*)?" + CLOCK + r"\s*IST", text, re.I)
        if kick and re.search(r"online", kick[0] + text[kick.end():kick.end()+24], re.I):
            return moment(kick.groups()), None, "Online"
        if re.search("Indian Time|\\bIST\\b", text, re.I):
            start = re.search(CLOCK + r"(?: IST)?:\s*(?:the )?(?:contest|hackathon) starts", text, re.I)
            end = re.search(CLOCK + r"(?: IST)?:\s*(?:the )?(?:contest|hackathon) ends", text, re.I)
            if start and end:
                return moment(start.groups()), moment(end.groups()), "Online"
        span = re.search(r"(?:happening|held|conducted) on (\d{1,2})\s*[&–-]\s*" + DAY, text, re.I)
        if span and "conducted online" in text.lower():
            first, last, month, year = span.groups()
            return moment((first, month, year)), moment((last, month, year)).replace(hour=23, minute=59, second=59), "Online"
    local = re.search(r"(?:in person at|head to) (IIT Hyderabad) on " + DAY, text, re.I)
    if local:
        day = moment(local.groups()[1:])
        return day, day.replace(hour=23, minute=59, second=59), local[1]
    span = re.search(r"\b(?:Event )?Dates?\s*:\s*(\d{1,2})\s*(?:&|–|-|and)\s*" + DAY, text, re.I)
    place = re.search(r"Venue:\s*([^.;]{3,150}?\bHyderabad\b)", text, re.I)
    if span and place:
        first, last, month, year = span.groups()
        return moment((first, month, year)), moment((last, month, year)).replace(hour=23, minute=59, second=59), place[1]
    return None


def parse_detail(soup, identity):
    canonical = soup.select_one('link[rel="canonical"]')
    url = canonical.get("href", "") if canonical else ""
    match = DETAIL.fullmatch(url)
    if not match or match[1] != identity or not soup.h1 or not soup.h2:
        return None
    text = " ".join(" ".join(soup.stripped_strings).split())
    text = re.split(r"Contact the organi|Related Opportunities|Similar Opportunities", text, maxsplit=1)[0]
    if re.search(r"(event|hackathon|contest) (?:is |has been )?(cancelled|postponed)", text, re.I):
        return None
    window = schedule(text)
    if not window:
        return None
    start, end, place = window
    if end and end <= start:
        return None
    deadline = re.search(r"(\d{1,2} [a-z]{3}'\d{2}, \d{1,2}:\d{2} [AP]M) IST Registration Deadline", text, re.I)
    registration = datetime.strptime(deadline[1], "%d %b'%y, %I:%M %p").replace(tzinfo=IST) if deadline else None
    if not end and registration and registration > start:
        registration = None
    image = soup.select_one('meta[property="og:image"]')
    online = place == "Online"
    title = soup.h1.get_text(" ", strip=True)
    description = ("Online kickoff. See the organizer page for submission details." if not end else
                   "Online contest." if online else "In-person event. Check the organizer page for eligibility and qualifying rounds.")
    return Event(title=title, event_url=url, registration_url=url, source="unstop",
                 date_time=start, start_date=start, end_date=end, registration_deadline=registration,
                 organizer=soup.h2.get_text(" ", strip=True), categories=["Hackathon"],
                 mode="online" if online else "offline", mode_location=place, location=place,
                 city=None if online else "Hyderabad", country=None if online else "India",
                 description=description, is_free=None,
                 poster_image_url=select_poster(image.get("content"), url) if image else None)


def collect_unstop(fetch=fetch_page, now=None):
    now = now or datetime.now(timezone.utc)
    html = fetch(ROOT)
    events = {e.event_url: e for e in unstop_events(html) if e}
    queue = dict(links(BeautifulSoup(html, "html.parser")))
    if not queue and not events:
        raise ValueError("Unstop listing has no recognized opportunities")
    received = 0
    visited = set()
    # A single level of related opportunities supplements the small public list.
    for depth in range(2):
        for identity, url in list(queue.items())[:20]:
            if identity in visited:
                continue
            visited.add(identity)
            try:
                soup = BeautifulSoup(fetch(url + "/amp"), "html.parser")
                if not soup.h1:
                    continue
                received += 1
                if not depth:
                    for other_id, other in links(soup):
                        queue.setdefault(other_id, other)
                event = parse_detail(soup, identity)
                if event:
                    events[event.event_url] = event
            except (requests.RequestException, TypeError, ValueError, KeyError):
                continue
    if not received and not events:
        raise RuntimeError("No Unstop detail pages available")
    return [e for e in events.values() if (e.end_date or e.date_time) > now]
