import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

import monster_jam


API_BASE = "https://app.ticketmaster.com/discovery/v2"
VENUE_NAME = "MetLife Stadium"
VENUE_CITY = "East Rutherford"
VENUE_STATE = "NJ"
TIMEZONE_NAME = "America/New_York"
OUTPUT_FILE = "events.json"

REQUEST_TIMEOUT = 30
PAGE_SIZE = 200

# Retry temporary Ticketmaster/network failures before giving up.
MAX_API_ATTEMPTS = 4
RETRY_DELAYS_SECONDS = (5, 15, 30)
RATE_LIMIT_RETRY_DELAYS_SECONDS = (30, 60, 120)
RETRYABLE_STATUS_CODES = {
    429,
    500,
    502,
    503,
    504,
}

# Ask Ticketmaster for a short lookback when possible.
# The generator independently handles reliable 7-day retention.
RETENTION_DAYS = 7


def get_api_key():
    api_key = os.environ.get("TICKETMASTER_API_KEY")

    if not api_key:
        raise RuntimeError(
            "TICKETMASTER_API_KEY environment variable is not set."
        )

    return api_key


def get_retry_delay(response, retry_index):
    """
    Choose how long to wait before retrying.

    For a 429 response, honor Ticketmaster's Retry-After header
    when it contains a numeric number of seconds. Otherwise use
    a more conservative rate-limit backoff.

    Other temporary failures use a shorter backoff.
    """
    if response is not None and response.status_code == 429:
        retry_after = response.headers.get("Retry-After")

        if retry_after:
            try:
                retry_after_seconds = float(retry_after)

                if retry_after_seconds >= 0:
                    return retry_after_seconds
            except ValueError:
                pass

        return RATE_LIMIT_RETRY_DELAYS_SECONDS[retry_index]

    return RETRY_DELAYS_SECONDS[retry_index]


def api_get(session, api_key, path, params=None):
    if params is None:
        params = {}

    params = dict(params)
    params["apikey"] = api_key

    url = f"{API_BASE}/{path}"

    for attempt in range(1, MAX_API_ATTEMPTS + 1):
        response = None

        try:
            response = session.get(
                url,
                params=params,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code in RETRYABLE_STATUS_CODES:
                if attempt >= MAX_API_ATTEMPTS:
                    response.raise_for_status()

                retry_index = attempt - 1
                delay = get_retry_delay(
                    response,
                    retry_index,
                )

                print(
                    f"Ticketmaster returned HTTP "
                    f"{response.status_code}. "
                    f"Retrying in {delay:g} seconds "
                    f"(attempt {attempt + 1} of "
                    f"{MAX_API_ATTEMPTS})..."
                )

                time.sleep(delay)
                continue

            response.raise_for_status()
            return response.json()

        except (
            requests.exceptions.Timeout,
            requests.exceptions.ConnectionError,
        ) as error:
            if attempt >= MAX_API_ATTEMPTS:
                raise

            retry_index = attempt - 1
            delay = get_retry_delay(
                response,
                retry_index,
            )

            print(
                f"Ticketmaster request failed: "
                f"{error}. "
                f"Retrying in {delay:g} seconds "
                f"(attempt {attempt + 1} of "
                f"{MAX_API_ATTEMPTS})..."
            )

            time.sleep(delay)

    raise RuntimeError(
        "Ticketmaster request failed after all retry attempts."
    )


def find_metlife_venue(session, api_key):
    data = api_get(
        session,
        api_key,
        "venues.json",
        {
            "keyword": VENUE_NAME,
            "size": 50,
        },
    )

    venues = data.get("_embedded", {}).get("venues", [])

    for venue in venues:
        name = venue.get("name", "")
        city = venue.get("city", {}).get("name", "")
        state = venue.get("state", {}).get("stateCode", "")

        if (
            name.casefold() == VENUE_NAME.casefold()
            and city.casefold() == VENUE_CITY.casefold()
            and state.casefold() == VENUE_STATE.casefold()
        ):
            return venue

    for venue in venues:
        name = venue.get("name", "")
        state = venue.get("state", {}).get("stateCode", "")

        if (
            name.casefold() == VENUE_NAME.casefold()
            and state.casefold() == VENUE_STATE.casefold()
        ):
            return venue

    candidates = []

    for venue in venues:
        candidates.append(
            {
                "name": venue.get("name"),
                "city": venue.get("city", {}).get("name"),
                "state": venue.get("state", {}).get("stateCode"),
                "id": venue.get("id"),
            }
        )

    raise RuntimeError(
        "Could not identify MetLife Stadium in Ticketmaster venue results.\n"
        f"Candidates returned: {json.dumps(candidates, indent=2)}"
    )


def get_start_datetime():
    eastern = ZoneInfo(TIMEZONE_NAME)

    now_eastern = datetime.now(eastern)

    start_of_today = now_eastern.replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )

    retention_start = start_of_today - timedelta(
        days=RETENTION_DAYS
    )

    return retention_start.astimezone(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def fetch_events(session, api_key, venue_id):
    all_events = []
    page_number = 0

    while True:
        data = api_get(
            session,
            api_key,
            "events.json",
            {
                "venueId": venue_id,
                "startDateTime": get_start_datetime(),
                "size": PAGE_SIZE,
                "page": page_number,
                "sort": "date,asc",
            },
        )

        # A successful HTTP response can still be an incomplete result.
        # Reject malformed/missing pagination rather than emptying the feeds.
        if not isinstance(data, dict):
            raise RuntimeError("Ticketmaster returned a non-object response")
        page_info = data.get("page")
        if not isinstance(page_info, dict):
            raise RuntimeError("Ticketmaster response missing pagination metadata")
        total_pages = page_info.get("totalPages")
        total_elements = page_info.get("totalElements")
        if (
            not isinstance(total_pages, int)
            or total_pages < 1
            or not isinstance(total_elements, int)
            or total_elements < 0
            or total_pages > 1000
        ):
            raise RuntimeError("Ticketmaster returned invalid pagination totals")
        if page_info.get("number", page_number) != page_number:
            raise RuntimeError("Ticketmaster returned the wrong event page")
        embedded = data.get("_embedded", {})
        if not isinstance(embedded, dict):
            raise RuntimeError("Ticketmaster returned invalid embedded data")
        events = embedded.get("events", [])
        if not isinstance(events, list):
            raise RuntimeError("Ticketmaster returned invalid event records")
        if total_elements > 0 and not events:
            raise RuntimeError("Ticketmaster reported events but returned none")
        if any(not isinstance(event, dict) or not event.get("id") for event in events):
            raise RuntimeError("Ticketmaster returned an event without an ID")
        all_events.extend(events)

        if page_number + 1 >= total_pages:
            break

        page_number += 1

    # A partial series of otherwise valid pages is still unsafe.
    if len(all_events) < total_elements:
        raise RuntimeError(
            "Ticketmaster pagination was incomplete "
            f"({len(all_events)} of {total_elements} events received)"
        )

    deduplicated = {}

    for event in all_events:
        event_id = event.get("id")

        if event_id:
            deduplicated[event_id] = event

    return list(deduplicated.values())


def exclusion_reason(event):
    """
    Remove only listings that are not actual stadium events.

    Giants/Jets filtering is intentionally NOT done here anymore.
    generate_calendar.py decides which legitimate events belong
    in each of the two calendar feeds.
    """
    if event.get("test"):
        return "Ticketmaster test event"

    name = event.get("name", "").strip()
    lower_name = " ".join(name.casefold().split())

    if monster_jam.is_extra(event):
        return "Monster Jam add-on"

    # Ticketmaster sometimes creates separate suite-ticket listings
    # for an otherwise legitimate event.
    if "individual suite ticket" in lower_name:
        return "Individual suite ticket listing"

    junk_terms = (
        "parking",
        "official platinum",
        "vip package",
        "suite rental",
        "suite package",
        "premium seating",
        "club seating",
        "club access",
        "hospitality package",
        "season ticket",
    )

    for term in junk_terms:
        if term in lower_name:
            return f"Ancillary listing: {term}"

    if lower_name.startswith("metlife stadium tour"):
        return "Stadium tour"

    if lower_name.startswith("metlife stadium vip tour"):
        return "Stadium tour"

    return None


def normalize_classifications(event):
    normalized = []

    for classification in event.get("classifications", []):
        normalized.append(
            {
                "segment": classification.get("segment", {}).get("name"),
                "genre": classification.get("genre", {}).get("name"),
                "subGenre": classification.get("subGenre", {}).get("name"),
            }
        )

    return normalized


def normalize_attractions(event):
    normalized = []

    for attraction in event.get(
        "_embedded", {}
    ).get("attractions", []):
        normalized.append(
            {
                "id": attraction.get("id"),
                "name": attraction.get("name"),
                "classifications": normalize_classifications(
                    attraction
                ),
            }
        )

    return normalized


def normalize_event(event):
    venues = event.get("_embedded", {}).get("venues", [])
    venue = venues[0] if venues else {}

    return {
        "id": event.get("id"),
        "name": event.get("name"),
        "url": event.get("url"),
        "start": event.get("dates", {}).get("start", {}),
        "status": event.get("dates", {}).get("status", {}).get("code"),
        "venue": {
            "name": venue.get("name", VENUE_NAME),
            "timeZone": venue.get("timezone", TIMEZONE_NAME),
            "address": venue.get("address", {}).get("line1"),
            "city": venue.get("city", {}).get("name"),
            "state": venue.get("state", {}).get("stateCode"),
            "postalCode": venue.get("postalCode"),
        },
        "classifications": normalize_classifications(event),
        "attractions": normalize_attractions(event),
    }


def main():
    try:
        api_key = get_api_key()

        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": (
                    "metlife-stadium-calendar/1.0 "
                    "(GitHub Actions calendar generator)"
                )
            }
        )

        venue = find_metlife_venue(session, api_key)

        venue_id = venue.get("id")

        if not venue_id:
            raise RuntimeError("MetLife Stadium venue ID was missing.")

        print(
            f"Using venue: {venue.get('name')} "
            f"({venue.get('city', {}).get('name')}, "
            f"{venue.get('state', {}).get('stateCode')})"
        )
        print(f"Ticketmaster venue ID: {venue_id}")

        raw_events = fetch_events(session, api_key, venue_id)

        included_events = []
        excluded_events = []

        for event in raw_events:
            reason = exclusion_reason(event)

            if reason:
                excluded_events.append(
                    {
                        "id": event.get("id"),
                        "name": event.get("name"),
                        "reason": reason,
                    }
                )
                continue

            included_events.append(
                normalize_event(event)
            )

        payload = {
            "generatedAt": datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
            "source": "Ticketmaster Discovery API",
            "venueId": venue_id,
            "venue": {
                "name": venue.get("name"),
                "city": venue.get("city", {}).get("name"),
                "state": venue.get("state", {}).get("stateCode"),
            },
            "eventCount": len(included_events),
            "excludedCount": len(excluded_events),
            "excludedEvents": excluded_events,
            "events": included_events,
        }

        with open(
            OUTPUT_FILE,
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                payload,
                file,
                indent=2,
                ensure_ascii=False,
            )
            file.write("\n")

        print()
        print(
            f"Ticketmaster events returned: "
            f"{len(raw_events)}"
        )
        print(
            f"Legitimate stadium events kept: "
            f"{len(included_events)}"
        )
        print(
            f"Ancillary listings excluded: "
            f"{len(excluded_events)}"
        )
        print(f"Wrote {OUTPUT_FILE}")

        if excluded_events:
            print()
            print("Excluded ancillary listings:")

            for event in excluded_events:
                print(
                    f"- {event['name']} "
                    f"({event['reason']})"
                )

    except Exception as error:
        print(
            f"ERROR: {error}",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
