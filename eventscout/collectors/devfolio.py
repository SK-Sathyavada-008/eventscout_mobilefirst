"""Devfolio directory metadata, excluding past events and participant profile photos."""
import json
import re
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

from eventscout.models.event import Event
from eventscout.processors.normalizer import select_poster


def collect_devfolio(html=None):
    if html is None:
        response = requests.get("https://devfolio.co/hackathons", timeout=20)
        response.raise_for_status()
        html = response.content
    script = BeautifulSoup(html, "html.parser").select_one("#__NEXT_DATA__")
    if not script:
        raise ValueError("Missing Devfolio directory")
    queries = json.loads(script.text)["props"]["pageProps"]["dehydratedState"]["queries"]
    directory = next(q["state"]["data"] for q in queries if q["queryKey"] == "fetchAllHackathonTypes")
    events = {}
    for section in ("open_hackathons", "upcoming_hackathons", "featured_hackathons"):
        for item in directory.get(section) or []:
            slug = item.get("slug") or ""
            if not re.fullmatch("[a-z0-9-]+", slug) or not item.get("starts_at") or not item.get("ends_at"):
                continue
            start = datetime.fromisoformat(item["starts_at"])
            end = datetime.fromisoformat(item["ends_at"])
            if not start.tzinfo or not end.tzinfo or end <= start or end <= datetime.now(timezone.utc):
                continue
            url = f"https://{slug}.devfolio.co/"
            settings = item.get("settings") or {}
            deadline = settings.get("reg_ends_at")
            place = "Online" if item.get("is_online") else "In person – see organizer page"
            events[url] = Event(
                title=item["name"], source="devfolio", organizer="See organizer page",
                event_url=url, registration_url=url, date_time=start, start_date=start, end_date=end,
                registration_deadline=datetime.fromisoformat(deadline) if deadline else None,
                mode="online" if item.get("is_online") else "offline", location=place, mode_location=place,
                categories=["Hackathon"], is_free=None,
                poster_image_url=select_poster(settings.get("featured_cover_img_v2") or settings.get("featured_cover_img"), url),
            )
    return list(events.values())
