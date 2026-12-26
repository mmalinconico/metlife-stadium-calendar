# MetLife Stadium Calendar

Automatically generated iCalendar feeds for events at MetLife Stadium in East Rutherford, New Jersey.

The calendars update twice daily using Ticketmaster and a separate Monster Jam schedule check. GitHub Pages publishes both subscriptions.

## Calendar Feeds

### MetLife Stadium Events

Designed for someone who already subscribes to the official New York Giants calendar and a separate NFL postseason calendar.

Includes:

- New York Jets regular-season and preseason games at MetLife Stadium
- Concerts
- College football
- Soccer
- Wrestling
- Other legitimate public events at MetLife Stadium

Excludes:

- New York Giants games
- NFL postseason games
- Stadium tours
- Parking-only listings
- Season-ticket listings
- Suite, hospitality, premium-seating, and similar ancillary Ticketmaster listings

Subscription URL:

https://mmalinconico.github.io/metlife-stadium-calendar/metlife-stadium-calendar.ics

### MetLife Stadium All Events

Includes all legitimate public events at MetLife Stadium, including New York Giants games and NFL postseason games.

Still excludes non-event or ancillary listings such as stadium tours, parking, season tickets, suites, hospitality packages, and similar Ticketmaster products.

Subscription URL:

https://mmalinconico.github.io/metlife-stadium-calendar/metlife-stadium-all-events.ics

## Event Retention

Completed events remain in both calendars for approximately 7 days before being removed.

Because Ticketmaster may stop returning an event shortly after it occurs, the generator also uses the previously published calendar as a short-term historical cache so recent completed events remain available.

A future event temporarily missing from Ticketmaster is carried forward for up to 48 hours, unless it is explicitly canceled or excluded by feed rules. Sudden large losses or incomplete API responses stop publication rather than replace a healthy calendar.

## Updates

A GitHub Actions workflow runs twice daily and can also be run manually.

The workflow:

1. Runs offline regression tests.
2. Fetches and checks Ticketmaster event data, excluding ancillary listings.
3. Checks Monster Jam's schedule once for both feeds and matches performances to Ticketmaster.
4. Generates both calendar feeds using existing historical caches.
5. Validates both `.ics` files for format and event consistency.
6. Commits only if a calendar actually changes.

A separate **Test MetLife Stadium Calendar** workflow checks pull requests targeting `main`. It does not contact Ticketmaster or publish feeds. Tests may also be run locally using `python -m unittest -v test_metlife`.

## Calendar Details

- Time zone: `America/New_York`
- Location: `MetLife Stadium`
- Timed events use the published Ticketmaster start time when available.
- Events with a known date but no confirmed start time are created as all-day events.
- Sports events normally use a 3-hour duration.
- NJSIAA multi-game high-school football championship dates are recognized across calendar years. They use a **12-hour estimated window** from Ticketmaster's advertised start when the day's individual kickoff schedule is not available. Specific verified date-by-date times can override this estimate (as for November 28–29, 2026). Ordinary football games keep their 3-hour duration.
- Concerts end at 11:00 PM local time when possible.
- Other timed events default to a 4-hour duration.
- Stable event IDs are used so updates modify existing calendar entries rather than creating duplicates.

## Monster Jam

Each update looks for East Rutherford dates on the [official tour schedule](https://www.monsterjam.com/en-us/tickets/). It verifies the venue and reads the local performance starts. Doors, Pit Party, Trackside, VIP upgrades and other add-ons do not get separate events. Monster Energy AMA Supercross remains a separate event.

The official website sometimes returns HTTP 403 to GitHub Actions. If the site is unavailable or its format changes, the run logs a warning and checks [GreenFlag TV's Monster Jam calendar](https://www.greenflagtv.com/calendars/monster-jam/) for MetLife Stadium in East Rutherford. A date with no firm start appears as an all-day event. The backup preserves previously confirmed official times. If both checks fail, the calendars keep published upcoming performances while Ticketmaster updates continue. The usual seven-day retention still applies.

Ticketmaster takes priority for the same local date and performance. Matches use a known Ticketmaster ID or the closest local start on that date, with each show matched once. Separate performances keep separate calendar UIDs. When the source or time changes, the previous UID is recovered from All Events. The Ticketmaster completeness check uses actual Ticketmaster IDs and ignores supplemental-only performances.

## Publishing

GitHub Pages hosts the generated `.ics` subscription feeds.
