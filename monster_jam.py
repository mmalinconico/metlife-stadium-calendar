"""Discover MetLife performances from Monster Jam's US tour schedule."""
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests

SITE = "https://www.monsterjam.com"
SCHEDULE = SITE + "/en-us/tickets/"
NY = ZoneInfo("America/New_York")
CITY_PATH = "/en-us/events/east-rutherford-nj/"
BRAND = re.compile(r"\bmonster[\W_]*jam\b", re.I)
EXTRAS = re.compile(
    r"\b(pit[\W_]*party|early access|trackside|meet (?:and |& )?greet|"
    r"post[\W_]*show|vip|(?:total|all) access|add[\W_]*on|upgrade|"
    r"parking|merchandise|pit pass|souvenir|ride truck|photo opportunity)\b", re.I
)


def is_monster_jam(event):
    """Both raw and normalized Ticketmaster records can identify the attraction."""
    attractions = event.get("attractions") or event.get("_embedded", {}).get("attractions", [])
    return bool(BRAND.search(event.get("name") or "")) or any(
        BRAND.search(item.get("name") or "") for item in attractions
    )


def is_extra(event):
    return is_monster_jam(event) and bool(EXTRAS.search(event.get("name") or ""))


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = set()
        self.parts = []
        self.hidden = False
        self.feed(html)
        self.close()
        self.text = " ".join(" ".join(self.parts).split())

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.hidden = True
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.add(href)

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def event_urls(html):
    page = Page(html)
    paths = set()
    for href in page.links:
        url = urlsplit(urljoin(SCHEDULE, href))
        if url.hostname not in {"www.monsterjam.com", "monsterjam.com"}:
            continue
        if re.fullmatch(r"/en-us/events/[\w-]+/[\w-]+/?", url.path, re.I):
            paths.add(url.path.rstrip("/") + "/")
    local = sorted(SITE + path for path in paths if path.lower().startswith(CITY_PATH))
    if not paths or (not local and re.search(r"East Rutherford|MetLife Stadium", page.text, re.I)):
        raise ValueError("Monster Jam schedule links are missing or unrecognized")
    return local


def performance_times(html):
    """Read only performance starts. Doors, trackside and Pit Party also have times."""
    text = Page(html).text
    venue = re.search(r"\[VenueName\]\s*=>\s*([^[]+)", text, re.I)
    if venue:
        if venue[1].strip().casefold() != "metlife stadium":
            raise ValueError("Unexpected Monster Jam venue in East Rutherford")
    elif not re.search(r"\bVenue Information\s+MetLife Stadium\b", text, re.I):
        raise ValueError("Could not verify the Monster Jam venue")

    # The site prints local ISO timestamps as well as a labeled schedule.
    stamps = re.findall(r"\[PerformanceTime\]\s*=>\s*(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", text)
    starts = {datetime.fromisoformat(value).replace(tzinfo=NY) for value in stamps}
    rows = re.split(r"\bDay\s+[a-z]+,\s+", text, flags=re.I)[1:]
    displayed = set()
    for row in rows:
        date = re.match(r"([a-z]+)\s+(\d{1,2}),\s+(\d{4})", row, re.I)
        clock = re.search(r"\bStart Time\s+(\d{1,2}:\d\d)\s*([AP]M)\b", row, re.I)
        if not date or not clock:
            raise ValueError("Incomplete Monster Jam schedule row")
        value = f"{date[1][:3]} {date[2]} {date[3]} {clock[1]}{clock[2]}"
        displayed.add(datetime.strptime(value, "%b %d %Y %I:%M%p").replace(tzinfo=NY))

    count = re.search(r"\[TotalPerformances\]\s*=>\s*(\d+)", text)
    if starts and displayed and starts != displayed:
        raise ValueError("Monster Jam performance times disagree")
    times = displayed or starts
    if not times or (count and len(times) != int(count[1])):
        raise ValueError("Missing or incomplete Monster Jam performance times")
    return sorted(times)


def download(session, url):
    for delay in (2, 4, None):
        try:
            response = session.get(url, timeout=(5, 15), allow_redirects=False)
            if response.status_code == 200:
                return response.content.decode("utf-8", errors="replace")
            if response.status_code not in {429, 500, 502, 503, 504}:
                raise ValueError(f"Unexpected Monster Jam HTTP status {response.status_code}")
            response.raise_for_status()
        except requests.RequestException:
            if delay is None:
                raise
            time.sleep(delay)


def fetch_shows(cutoff):
    """Fetch the index once, then only East Rutherford dates, once for both feeds."""
    shows = {}
    with requests.Session() as session:
        session.headers["User-Agent"] = "metlife-stadium-calendar/1.0 (GitHub Actions)"
        for url in event_urls(download(session, SCHEDULE)):
            for start in performance_times(download(session, url)):
                if start.date() < cutoff:
                    continue
                shows[start] = {
                    "name": "Monster Jam", "url": url,
                    "venue": {"name": "MetLife Stadium"},
                    "classifications": [{"segment": "Sports", "genre": "Motorsports/Racing"}],
                    "start": {
                        "localDate": start.date().isoformat(),
                        "dateTime": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                    },
                }
    return [shows[start] for start in sorted(shows)]
