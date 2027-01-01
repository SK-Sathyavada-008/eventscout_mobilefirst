"""Read-only verification of EventScout's scheduled production pipeline."""
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

API = "https://eventscout-mobilefirst.onrender.com"
APP = "https://eventscout-mobilefirst.vercel.app"
CACHE = Path(os.environ.get("RUNNER_TEMP", ".")) / "scrape-state.json"
SCHEDULED = os.environ.get("GITHUB_EVENT_NAME") == "schedule"


def summary(text):
    print(text, flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as output:
        print(text, file=output)


def stamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def cycle_slot(now):
    anchor = now.replace(hour=1, minute=41, second=0, microsecond=0)
    period = timedelta(hours=6)
    return anchor + ((now - anchor) // period) * period


def successful_run(runs, slot):
    # Use the earliest successful scheduled job so later skips link to its report.
    return min((run for run in runs if run["event"] == "schedule"
                and run["conclusion"] == "success" and slot <= stamp(run["created_at"]) < slot + timedelta(hours=6)),
               key=lambda run: run["created_at"], default=None)


def prior_report(slot):
    repo = os.environ["GITHUB_REPOSITORY"]
    url = f"https://api.github.com/repos/{repo}/actions/workflows/scrape.yml/runs?event=schedule&per_page=20"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"]})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return successful_run(json.load(response)["workflow_runs"], slot)
    except (OSError, ValueError, KeyError):
        # A GitHub API failure must never prevent a wake attempt.
        return None


def wake():
    first = datetime.now(timezone.utc)
    slot = cycle_slot(first)
    if SCHEDULED:
        previous = prior_report(slot)
        if previous:
            summary(f"Already verified this cycle. [Open the scraper report]({previous['html_url']}).")
            with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                print("skip=true", file=output)
            return
    deadline = time.monotonic() + 1300
    state = {}
    summary(f"## EventScout · {os.environ.get('GITHUB_EVENT_NAME')} · {first:%Y-%m-%d %H:%M UTC}")
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(API + "/health/scrapers", timeout=90) as response:
                state = json.load(response)
            print(state["status"], state["due"], flush=True)
            if state["status"] == "completed" and stamp(state["due"]) > datetime.now(timezone.utc):
                cycle = state["completed"]
                if not SCHEDULED or stamp(cycle["started"]) >= slot - timedelta(minutes=5):
                    CACHE.write_text(json.dumps(state))
                    summary(f"Cycle {cycle['started']} to {cycle['finished']}  \nNext due {state['due']}")
                    initialized = state.get("scheduler_initialized")
                    if initialized:
                        fresh = stamp(initialized) >= first - timedelta(seconds=5)
                        summary(f"Scheduler initialized {initialized} ({'near or after this request' if fresh else 'before this request'}).")
                    if not SCHEDULED:
                        summary("Latest completed cycle only. This check does not trigger a manual scrape.")
                    return
        except (OSError, ValueError, KeyError) as error:
            print(type(error).__name__, flush=True)
        time.sleep(25)
    summary("**Failed to confirm a fresh completed cycle.**")
    for row in state.get("sources", []):
        summary(f"- {row['source']} · {row['status']} · {row.get('inserted', 0)} inserted")
    raise SystemExit(1)


def explore():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, timezone_id="Asia/Kolkata")
        page.goto(APP + "/explore", wait_until="domcontentloaded", timeout=60000)
        links = page.locator('a[href^="/events/"]')
        links.first.wait_for(timeout=60000)
        page.wait_for_timeout(2500)
        ids = set(links.evaluate_all("els => els.map(e => e.pathname.split('/')[2])"))
        browser.close()
        return ids


def report(state, visible):
    cycle = state["completed"]
    rows = cycle["sources"]
    missing = set(state["registry"]) - {r["source"] for r in rows}
    problems = [f"{name} missing" for name in sorted(missing)]
    if not rows or not state.get("running"):
        problems.append("Scheduler stopped or no results")
    if visible is None:
        problems.append("Explore page verification failed")
    verified = set()
    unknown = 0
    lines = []
    for row in rows:
        name, status = row["source"], row["status"]
        ids = set(row.get("inserted_ids", []))
        seen = ids & (visible or set())
        verified.update(seen)
        if status not in ("ok", "empty"):
            problems.append(f"{name} {status}")
        if SCHEDULED and (not row.get("finished") or stamp(row["finished"]) < stamp(cycle["started"])):
            problems.append(f"{name} has no fresh result")
        if len(ids) != row["inserted"]:
            unknown += abs(row["inserted"] - len(ids))
            if SCHEDULED:
                problems.append(f"{name} missing insert IDs")
        if visible is not None and ids - seen:
            problems.append(f"{name} has {len(ids-seen)} inserts absent from Explore")
        detail = " ".join(str(row.get(k, "")) for k in ("error", "http_status")).strip()
        count = len(seen) if visible is not None and len(ids) == row["inserted"] else "?"
        lines.append(f"| {name} | {status} {detail} | {row['found']} | {row['inserted']} | {count} | {row['updated']} |")
    summary(f"### {len(rows)} scraper results · {sum(r['status']=='failed' for r in rows)} failed · "
            f"{sum(r['status']=='empty' for r in rows)} empty")
    summary(f"**{cycle['inserted']} inserted** · {cycle['updated']} updated")
    if visible is not None:
        summary(f"**{len(verified)} new listings confirmed** on [Explore]({APP}/explore) · {len(visible)} total visible")
    if unknown:
        summary(f"{unknown} inserts lack tracking IDs and could not be verified individually.")
    summary("| Scraper | Result | Found | Inserted | New on Explore | Updated |\n"
            "|---|---|---:|---:|---:|---:|\n" + "\n".join(lines))
    if verified:
        summary("#### New live listings\n" + "\n".join(
            f"- [{key}]({APP}/events/{key})" for key in sorted(verified) if re.fullmatch("[a-f0-9]{24}", key)))
    if problems:
        summary("### Needs attention\n" + "\n".join("- " + msg for msg in problems))
    return bool(problems)


if __name__ == "__main__":
    if sys.argv[1] == "wake":
        wake()
    else:
        state = json.loads(CACHE.read_text())
        visible = None
        for attempt in range(3):
            try:
                visible = explore()
                if all(set(r.get("inserted_ids", [])) <= visible for r in state["completed"]["sources"]):
                    break
            except Exception as exc:
                print(type(exc).__name__, flush=True)
            time.sleep(10)
        sys.exit(int(report(state, visible)))
