"""Devpost provides event-specific metadata in its public hackathon directory."""
from urllib.parse import urlparse

import requests

from eventscout.processors.normalizer import parse_date_range, select_poster


def collect_devpost(max_pages=4):
    items = []
    seen = set()
    for page in range(1, max_pages + 1):
        response = requests.get(
            "https://devpost.com/api/hackathons",
            params={"status[]": ["upcoming", "open"], "page": page}, timeout=20,
        )
        response.raise_for_status()
        rows = response.json()["hackathons"]
        if not rows:
            break
        for row in rows:
            url = row.get("url") or ""
            if url in seen or not (urlparse(url).hostname or "").endswith(".devpost.com"):
                continue
            if row.get("open_state") not in ("open", "upcoming") or row.get("invite_only"):
                continue
            period = row.get("submission_period_dates")
            start, end = parse_date_range(period)
            if not start or not end or start > end:
                continue
            seen.add(url)
            location = (row.get("displayed_location") or {}).get("location")
            themes = [t["name"] for t in row.get("themes", []) if t.get("name")]
            items.append({
                "title": row["title"], "event_url": url, "organizer": row.get("organization_name"),
                "date_time": start.isoformat(), "end_date": end.isoformat(),
                "submission_deadline": end.isoformat(), "mode_location": location,
                "poster_image_url": select_poster(row.get("thumbnail_url"), url),
                "categories": ["Hackathon", *themes],
                "description": f"Submission period: {period}." + (" Themes: " + ", ".join(themes) if themes else ""),
            })
    return items
