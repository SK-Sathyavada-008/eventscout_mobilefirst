"""
Playwright Generic Collector for EventScout.
Extracts event data from rendered DOM using dynamic CSS/XPath selectors and pagination,
with resilient fallbacks for single-page applications and varying website structures.
"""
import logging
import time
from typing import Any, Dict, List, Optional
from eventscout.processors.normalizer import parse_datetime_flexible, select_poster
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

from eventscout.collectors.base_collector import BaseCollector

logger = logging.getLogger("PlaywrightCollector")

FALLBACK_CONTAINER_SELECTORS = [
    "a[itemtype*='Event']",
    "[itemtype*='Event']",
    "a.item[href*='/hackathons/']",
    "a[href*='/hackathons/']",
    "a[href*='/competitions/']",
    "a[href*='/events/details/']",
    "a[href*='devpost.com']",
    "div[class*='HackathonCard']",
    "div[class*='hackathon-card']",
    "div[class*='hackathon_card']",
    "div[class*='opportunity-card']",
    "div[class*='event-card']",
    "div[class*='eventCard']",
    "div[class*='chapter_event']",
    "div.c-events-list__item",
    "div[class*='event-item']",
    "section.event-card-details",
    "div[class*='challenge-card']",
    "div.hackathon-tile",
    "article",
]


class PlaywrightCollector(BaseCollector):
    """
    DOM-based collector that runs headless Playwright and executes selectors
    defined in the source registry configuration.
    """

    def collect(self, max_pages: int = 3) -> List[Dict[str, Any]]:
        target_urls = self.config.get("target_urls")
        if not target_urls:
            target_urls = [self.target_url] if self.target_url else []

        if not target_urls:
            logger.error("No target_url specified for source %s", self.source_name)
            return []

        container_selector = self.config.get("container_selector")
        field_selectors = self.config.get("fields", {})
        pagination_config = self.config.get("pagination", {})
        wait_selector = self.config.get("wait_selector", container_selector)

        raw_events: List[Dict[str, Any]] = []
        seen_event_urls = set()

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                    viewport={"width": 1280, "height": 800},
                )
                page = context.new_page()
                page.set_default_timeout(3000)
                page.route("**/*", lambda route: route.abort() if route.request.resource_type in
                           {"image", "media", "font"} else route.continue_())
                loaded = False

                for target_url in target_urls:
                    logger.info("[%s] Navigating to %s", self.source_name, target_url)
                    try:
                        response = page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
                        if response and response.status >= 400:
                            continue
                        loaded = True
                    except Exception as nav_err:
                        logger.warning("[%s] Navigation warning for %s: %s", self.source_name, target_url, nav_err)
                        continue

                    # Wait for main elements with reasonable timeout
                    if wait_selector:
                        try:
                            page.wait_for_selector(wait_selector, timeout=6000)
                        except PlaywrightTimeoutError:
                            logger.debug("[%s] Settle wait on '%s' ended without match.", self.source_name, wait_selector)

                    # Settle time for dynamic JavaScript hydration
                    time.sleep(2.5)

                    pag_type = pagination_config.get("type", "scroll")
                    pages_scraped = 0

                    while pages_scraped < max_pages:
                        pages_scraped += 1

                        # Extract currently visible cards
                        cards = []
                        if container_selector:
                            cards = page.query_selector_all(container_selector)

                        # Fallback container matching if primary selector returned 0 cards
                        if not cards:
                            for fb_sel in FALLBACK_CONTAINER_SELECTORS:
                                candidate_cards = page.query_selector_all(fb_sel)
                                if candidate_cards and len(candidate_cards) >= 1:
                                    logger.info("[%s] Primary selector returned 0; fallback selector '%s' found %d cards.",
                                                self.source_name, fb_sel, len(candidate_cards))
                                    cards = candidate_cards
                                    break

                        logger.info("[%s] [%s] Page %d: Found %d item containers", self.source_name, target_url, pages_scraped, len(cards))

                        for idx, card in enumerate(cards):
                            event_data: Dict[str, Any] = {"_raw_index": idx}

                            for field_name, rule in field_selectors.items():
                                if isinstance(rule, str):
                                    rule = {"selector": rule, "type": "text"}

                                selector = rule.get("selector")
                                extract_type = rule.get("type", "text")
                                attr_name = rule.get("attribute", "href")
                                default_val = rule.get("default")

                                val = None
                                el = None

                                if selector in ("self", ".", "", "root"):
                                    el = card
                                elif selector:
                                    try:
                                        el = card.query_selector(selector)
                                    except Exception:
                                        el = None

                                if el:
                                    try:
                                        if extract_type == "text":
                                            val = el.inner_text()
                                        elif extract_type == "attribute":
                                            val = el.get_attribute(attr_name)
                                            if val and attr_name in ("href", "src"):
                                                val = urljoin(page.url, val)
                                        elif extract_type == "html":
                                            val = el.inner_html()
                                    except Exception as ex:
                                        logger.debug("[%s] Error extracting field %s: %s", self.source_name, field_name, ex)

                                # Fallbacks for missing required fields
                                if not val:
                                    if field_name in ("event_url", "registration_url") or attr_name == "href":
                                        card_href = card.get_attribute("href")
                                        if card_href:
                                            val = urljoin(page.url, card_href)
                                        else:
                                            a_el = card.query_selector("a[href]")
                                            if a_el and a_el.get_attribute("href"):
                                                val = urljoin(page.url, a_el.get_attribute("href"))

                                    elif field_name == "title":
                                        # Try heading or bold element inside card
                                        h_candidates = card.query_selector_all("h1, h2, h3, h4, h5, [class*='title'], [class*='event-name'], [class*='name'], [class*='heading'], strong")
                                        for h_el in h_candidates:
                                            t_text = (h_el.inner_text() or "").strip()
                                            if t_text and not t_text.lower().startswith("http"):
                                                val = t_text
                                                break
                                        if not val:
                                            img_el = card.query_selector("img[alt]")
                                            if img_el and img_el.get_attribute("alt") and not img_el.get_attribute("alt").lower().startswith("http"):
                                                val = img_el.get_attribute("alt").strip()
                                        if not val:
                                            # Fallback to lines of card text
                                            text_lines = [l.strip() for l in (card.inner_text() or "").split("\n") if l.strip()]
                                            for line in text_lines:
                                                if len(line) > 2 and not line.lower().startswith("http") and line.lower() not in ("in-person", "online", "hybrid", "free", "view", "register"):
                                                    val = line
                                                    break

                                    elif field_name in ("mode_location", "location", "venue", "city"):
                                        loc_candidates = card.query_selector_all(
                                            "[class*='location'], [class*='venue'], [class*='city'], [class*='place'], [class*='address'], "
                                            "[data-testid*='location'], [class*='badge'], [class*='pill'], [class*='tag'], [class*='chip'], [class*='info']"
                                        )
                                        for loc_el in loc_candidates:
                                            l_text = (loc_el.inner_text() or "").strip()
                                            if l_text and not l_text.lower().startswith("http") and len(l_text) < 150:
                                                val = l_text
                                                break

                                if val is None:
                                    val = default_val

                                if isinstance(val, str):
                                    val = val.strip()

                                event_data[field_name] = val

                            # If title still accidentally looks like a URL, recover from card text
                            if event_data.get("title") and str(event_data.get("title")).lower().startswith("http"):
                                text_lines = [l.strip() for l in (card.inner_text() or "").split("\n") if l.strip()]
                                for line in text_lines:
                                    if len(line) > 2 and not line.lower().startswith("http") and line.lower() not in ("in-person", "online", "hybrid", "free", "view", "register"):
                                        event_data["title"] = line
                                        break

                            # Prefer machine-readable starts over broad legacy selectors.
                            time_el = card.query_selector('[itemprop="startDate"], time[datetime]:not([itemprop="endDate"])')
                            start = (time_el.get_attribute("datetime") or time_el.get_attribute("content")) if time_el else None
                            if parse_datetime_flexible(start):
                                event_data["date_time"] = start
                            elif not parse_datetime_flexible(event_data.get("date_time")):
                                for el in card.query_selector_all("time, [class*='date'], [class*='start'], span, p"):
                                    value = (el.inner_text() or "").strip()
                                    if len(value) < 100 and not value.isdigit() and parse_datetime_flexible(value):
                                        event_data["date_time"] = value
                                        break

                            candidates = []
                            for img in card.query_selector_all("img"):
                                label = " ".join(img.get_attribute(k) or "" for k in ("alt", "class")).lower()
                                if any(k in label for k in ("avatar", "profile", "logo", "attendee", "icon")):
                                    continue
                                src = img.get_attribute("data-src") or img.get_attribute("data-original") or img.get_attribute("src")
                                poster = select_poster(src, page.url)
                                if poster:
                                    priority = any(k in label for k in ("banner", "cover", "poster", "event"))
                                    candidates.append((priority, poster))
                            if candidates:
                                event_data["poster_image_url"] = max(candidates, key=lambda item: item[0])[1]
                            elif card.query_selector("img"):
                                event_data["poster_image_url"] = None

                            # If location / mode_location is not yet found, attempt extraction from card
                            if not event_data.get("mode_location") and not event_data.get("location"):
                                card_text = (card.inner_text() or "").lower()
                                combined_text = f"{card_text} {str(event_data.get('title', '')).lower()} {str(event_data.get('event_url', '')).lower()}"

                                # 1. Check for Hyderabad keywords
                                if any(k in combined_text for k in ("hyderabad", "secunderabad", "cyberabad", "hitec city", "gachibowli", "madhapur", "t-hub", "vnrvjiet")):
                                    event_data["mode_location"] = "Offline - Hyderabad"
                                    event_data["city"] = "Hyderabad"
                                    event_data["country"] = "India"
                                # 2. Check for explicit Online in card text
                                elif any(k in card_text for k in ("online", "virtual", "remote", "digital", "webinar", "zoom")):
                                    event_data["mode_location"] = "Online"
                                # 3. Check for specific venue classes
                                else:
                                    loc_candidates = card.query_selector_all(
                                        "[class*='location'], [class*='venue'], [class*='city'], [class*='place'], [class*='address'], [data-testid*='location']"
                                    )
                                    for loc_el in loc_candidates:
                                        l_text = (loc_el.inner_text() or "").strip()
                                        if l_text and not l_text.lower().startswith("http") and len(l_text) < 150:
                                            event_data["mode_location"] = l_text
                                            break
                                # 4. If still not found, check if source is online-first platform or hackathon
                                if not event_data.get("mode_location"):
                                    if any(p in self.source_name.lower() for p in ("devpost", "devfolio", "hackerearth", "reactor", "unstop", "aws_community")):
                                        event_data["mode_location"] = "Online"
                                    else:
                                        event_data["mode_location"] = "Online"

                            # Ensure valid event_url exists
                            if not event_data.get("event_url"):
                                card_href = card.get_attribute("href")
                                if card_href:
                                    event_data["event_url"] = urljoin(page.url, card_href)
                                else:
                                    a_el = card.query_selector("a[href]")
                                    if a_el and a_el.get_attribute("href"):
                                        event_data["event_url"] = urljoin(page.url, a_el.get_attribute("href"))

                            # If page or target URL is specifically a Hyderabad chapter/event, ensure Hyderabad location
                            if "hyderabad" in target_url.lower() or "hyderabad" in page.url.lower():
                                if not event_data.get("city") or event_data.get("mode_location") == "Online":
                                    event_data["city"] = "Hyderabad"
                                    event_data["country"] = "India"
                                    event_data["mode_location"] = "Offline - Hyderabad"

                            ev_url_val = event_data.get("event_url") or event_data.get("title")
                            # Retain if title exists and not duplicate
                            if event_data.get("title") and len(str(event_data.get("title"))) > 1:
                                if ev_url_val not in seen_event_urls:
                                    seen_event_urls.add(ev_url_val)
                                    raw_events.append(event_data)

                        # Check pagination
                        if pages_scraped >= max_pages:
                            break

                        if pag_type == "scroll":
                            prev_height = page.evaluate("document.body.scrollHeight")
                            page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
                            time.sleep(2.5)
                            new_height = page.evaluate("document.body.scrollHeight")
                            if new_height == prev_height:
                                break
                        elif pag_type == "next_button":
                            next_btn_selector = pagination_config.get("selector")
                            if not next_btn_selector:
                                break
                            next_btn = page.query_selector(next_btn_selector)
                            if next_btn and next_btn.is_visible() and next_btn.is_enabled():
                                next_btn.click()
                                time.sleep(3)
                            else:
                                break
                        else:
                            break

                browser.close()
                if not loaded:
                    raise RuntimeError("No configured listing page loaded")

        except Exception as e:
            logger.error("[%s] Error running PlaywrightCollector: %s", self.source_name, e, exc_info=True)
            raise e

        logger.info("[%s] Successfully extracted %d raw events.", self.source_name, len(raw_events))
        return raw_events
