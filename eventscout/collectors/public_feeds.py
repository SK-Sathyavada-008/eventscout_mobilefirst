"""Public calendar responses used by the providers' own event pages."""
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup
from eventscout.collectors.calendars import listing, WORKSHOP, collect_calendar

FEEDS = {
    "aws community": "https://api.builder.aws.com/sms/entities?eventCategory=EVENT&eventStatus=PUBLISHED&pageSize=100",
    "hack2skill": "https://hack2skill.com/api/v1/innovator/public/event/list?page=1&records=100",
    "microsoft reactor": "https://developer.microsoft.com/reactor/api/events?page=",
    "hackerearth": "https://www.hackerearth.com/chrome-extension/events/",
    "dev.events": "https://dev.events/rss.xml",
}
IST = ZoneInfo("Asia/Kolkata")


def get(url):
    response = requests.get(url, timeout=12)
    response.raise_for_status()
    return response


def aws(data):
    for item in data["entityInfoWithMetadataList"]:
        if item.get("privacy") != "PUBLIC" or item.get("status") != "PUBLISHED":
            continue
        online = item.get("eventType") == "VIRTUAL"
        city = (item.get("location") or {}).get("addressDetails", {}).get("city")
        if not online and city != "Hyderabad":
            continue
        title = item["title"]
        yield listing("aws_community", title, "https://builder.aws.com/connect/event/" + item["eventId"],
                      datetime.fromtimestamp(int(item["startTime"]) / 1000, timezone.utc),
                      datetime.fromtimestamp(int(item["endTime"]) / 1000, timezone.utc),
                      "Workshop" if WORKSHOP.search(title) else "Meetup", item.get("description"), None,
                      city=None if online else city, venue=None if online else city,
                      mode="online" if online else "offline", host=item.get("companyName") or "AWS Community")


def reactor(data):
    for item in data["items"]:
        if (item.get("isSeries") or item.get("isTestEvent") or not item.get("isRegistrable")
                or not item.get("hasLivestreamSession") or "English" not in (item.get("languages") or [])):
            continue
        yield listing("microsoft_reactor", item["title"], "https://developer.microsoft.com/reactor/events/" + str(item["id"]),
                      datetime.fromisoformat(item["startDateTimeUtc"]), datetime.fromisoformat(item["endDateTimeUtc"]),
                      "Workshop" if WORKSHOP.search(item["title"] + " " + (item.get("eventType") or {}).get("name", ""))
                      else "Webinar", item.get("description"), item.get("featuredEventImage"), host="Microsoft Reactor")


def earth(data):
    for item in data["response"]:
        if item.get("status") not in ("UPCOMING", "ONGOING") or "/challenges/" not in item["url"]:
            continue
        yield listing("hackerearth", item["title"], item["url"], datetime.fromisoformat(item["start_utc_tz"]),
                      datetime.fromisoformat(item["end_utc_tz"]), "Hackathon" if "/hackathon/" in item["url"]
                      else "Competition", item.get("description"), item.get("cover_image"), host="HackerEarth")


def sprint(text):
    match = re.search(r"\b(build sprint|hackathon|coding phase|learning sprint)\s*:?\s*(\d{1,2} [A-Za-z]+) (?:–|-|to) (\d{1,2} [A-Za-z]+) (20\d\d)", text, re.I)
    if match:
        start, end = [datetime.strptime(day + " " + match[4], "%d %B %Y").replace(tzinfo=IST)
                      for day in match.group(2, 3)]
        return match[1], start, end.replace(hour=23, minute=59, second=59)
    # Cohorts publish month/day ranges within the year of the January intake.
    year = re.search(r"Registrations close on \d+ January (20\d\d)", text, re.I)
    learn = re.search(r"Cohort 1 Register.{0,120}?Learn (\d+ January) to (\d+ February)", text)
    if year and learn:
        return sprint(f"Learning sprint {learn[1]} to {learn[2]} {year[1]}")


def hack2skill(data, now):
    groups = data["data"]
    for item in (groups["flagshipEvents"] + groups["communityEvents"]):
        slug = item.get("eventUrl", "")
        if (item.get("status") != "APPROVED" or not re.fullmatch(r"[\w-]+", slug)
                or not item.get("registrationEnd") or datetime.fromisoformat(item["registrationEnd"]) <= now):
            continue
        url = "https://hack2skill.com/event/" + slug + "/"
        text = " ".join(BeautifulSoup(get(url).content, "html.parser").stripped_strings)
        dates = sprint(" ".join(text.split()))
        if not dates:
            continue
        stage, start, end = dates
        mode = item["tags"]["mode"]["value"]
        local = "Grand Finale, Hyderabad" in text
        if mode != "VIRTUAL" and not local:
            continue
        yield listing("hack2skill", item["title"] + " — " + stage, url, start, end,
                      "Workshop" if "learn" in stage.lower() else "Hackathon",
                      f"{item['title']} — {stage}. See the organizer page for eligibility and registration deadlines.",
                      item.get("thumbnail"), mode="hybrid" if local else "online", city="Hyderabad" if local else None,
                      venue="Finale in Hyderabad" if local else None, host="Hack2Skill")


def rss(content):
    for item in ElementTree.fromstring(content).findall("./channel/item"):
        text = item.findtext("description", "")
        match = re.search(r"is happening on (\w+ \d+, 20\d\d), (Online|Hyderabad)\b", text)
        if not match:
            continue
        online = match[2] == "Online"
        start = datetime.strptime(match[1], "%B %d, %Y").replace(tzinfo=timezone.utc if online else IST)
        title = item.findtext("title")
        yield listing("dev.events", title, item.findtext("link"), start, start.replace(hour=23, minute=59, second=59),
                      "Workshop" if WORKSHOP.search(title) else "Conference", text, None,
                      city=None if online else "Hyderabad", venue=None if online else "Hyderabad",
                      mode="online" if online else "offline")


def collect_feed(provider):
    url = FEEDS[provider]
    now = datetime.now(timezone.utc)
    if provider == "dev.events":
        try:
            return collect_calendar(provider)
        except requests.HTTPError:
            rows = rss(get(url).content)
    elif provider == "microsoft reactor":
        rows = []
        for page in range(1, 5):
            data = get(url + str(page)).json()
            rows.extend(reactor(data))
            if page >= data["totalPages"]:
                break
    elif provider == "hack2skill":
        rows = hack2skill(get(url).json(), now)
    else:
        rows = (aws if provider == "aws community" else earth)(get(url).json())
    return list({e.event_url: e for e in rows if e and (e.end_date or e.date_time) > now}.values())
