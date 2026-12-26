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
BACKUP_PAGE = "https://www.greenflagtv.com/calendars/monster-jam/"
BACKUP_FEED = BACKUP_PAGE.rstrip("/") + ".ics"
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
    attractions = event.get("attractions") or (event.get("_embedded") or {}).get("attractions") or []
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
    rows = re.split(r"\bDay\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,\s+", text, flags=re.I)[1:]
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


def show(day, url, start=None):
    result = {
        "name": "Monster Jam", "url": url,
        "venue": {"name": "MetLife Stadium"},
        "classifications": [{"segment": "Sports", "genre": "Motorsports/Racing"}],
        "start": {"localDate": day.isoformat()},
    }
    if start is not None:
        result["start"]["dateTime"] = start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return result


def fetch_shows(session, cutoff):
    """Fetch the index once, then only East Rutherford dates, once for both feeds."""
    shows = {}
    for url in event_urls(download(session, SCHEDULE)):
        for start in performance_times(download(session, url)):
            if start.date() >= cutoff:
                shows[start] = show(start.date(), url, start)
    return [shows[start] for start in sorted(shows)]


def backup_shows(text, cutoff):
    """GreenFlag TV's dedicated feed may have only a day, or an approximate time."""
    text = re.sub(r"\r?\n[ \t]", "", text).replace("\r", "").lstrip("\ufeff").strip()
    blocks = re.findall(r"^BEGIN:VEVENT\n(.*?)\nEND:VEVENT$", text, re.S | re.M)
    if (not text.startswith("BEGIN:VCALENDAR\n") or not text.endswith("\nEND:VCALENDAR")
            or not re.search(r"^X-WR-CALNAME:Monster Jam\b", text, re.M | re.I)
            or not blocks or len(blocks) != text.count("BEGIN:VEVENT")
            or len(blocks) != text.count("END:VEVENT")):
        raise ValueError("Incomplete or unexpected GreenFlag TV Monster Jam calendar")
    shows = {}
    for block in blocks:
        fields = dict(line.split(":", 1) for line in block.splitlines() if ":" in line)
        name = fields.get("SUMMARY", "")
        venue = fields.get("LOCATION", "")
        if not name or ("east rutherford" in name.casefold() and not venue):
            raise ValueError("Missing event details in the Monster Jam backup calendar")
        if not BRAND.search(name) or EXTRAS.search(name) or fields.get("STATUS") == "CANCELLED":
            continue
        if not re.search(r"\bMetLife Stadium\b", venue, re.I):
            continue
        if "east rutherford" not in (name + " " + venue).casefold():
            continue

        start = None
        if "DTSTART;VALUE=DATE" in fields:
            day = datetime.strptime(fields["DTSTART;VALUE=DATE"], "%Y%m%d").date()
        elif "DTSTART" in fields:
            start = datetime.strptime(fields["DTSTART"], "%Y%m%dT%H%M%SZ")
            start = start.replace(tzinfo=timezone.utc).astimezone(NY)
            day = start.date()
            if re.search(r"\b(approx|tbd|tba)\b", name, re.I):
                start = None
        else:
            raise ValueError("Unrecognized Monster Jam backup start")
        if day >= cutoff:
            shows[day, start] = show(day, BACKUP_PAGE, start)
    # A date placeholder and timed performances are never separate admissions.
    timed_days = {day for day, start in shows if start}
    return [item for (day, start), item in shows.items() if start or day not in timed_days]


def checked_shows(cutoff):
    """Distinguish a confirmed empty schedule from a failed auxiliary check."""
    with requests.Session() as session:
        session.headers["User-Agent"] = "metlife-stadium-calendar/1.0 (GitHub Actions)"
        try:
            shows = fetch_shows(session, cutoff)
            print(f"Official Monster Jam schedule checked. MetLife performances: {len(shows)}")
            return shows, "official"
        except (requests.RequestException, ValueError) as exc:
            print(f"::warning title=Monster Jam website unavailable::{exc}. "
                  "Checking GreenFlag TV's Monster Jam schedule.")
        try:
            shows = backup_shows(download(session, BACKUP_FEED), cutoff)
            print(f"Backup Monster Jam schedule checked. MetLife entries: {len(shows)}")
            return shows, "backup"
        except (requests.RequestException, ValueError) as exc:
            print(f"::warning title=Monster Jam backup unavailable::{exc}. "
                  "Keeping published shows and continuing Ticketmaster updates.")
            return [], "unavailable"
