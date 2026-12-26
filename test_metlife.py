"""Offline regression coverage for both MetLife subscription feeds."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import fetch_events as fetch
import generate_calendar as cal
import check_source
import validate_ics
import monster_jam as mj

NY = ZoneInfo("America/New_York")


def event(name="New York Jets v. Cleveland Browns", ident="1", segment="Sports",
          genre="Football", local=None, hour=13, attractions=None, status="onsale"):
    if local is None:
        local = (datetime.now(NY) + timedelta(days=30)).date()
    begin = datetime(local.year, local.month, local.day, hour, tzinfo=NY)
    return {
        "id": ident, "name": name, "url": f"https://ticketmaster.com/event/{ident}",
        "start": {"localDate": local.isoformat(),
                  "dateTime": begin.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")},
        "status": status, "venue": {"name": "MetLife Stadium"},
        "classifications": [{"segment": segment, "genre": genre, "subGenre": None}],
        "attractions": [{"name": n, "classifications": []} for n in (attractions or [])],
    }


def snapshot(path, events, all_events=False, playoff_days=frozenset()):
    cal.generate_feed(events, Path(path),
        "MetLife Stadium All Events" if all_events else "MetLife Stadium Events",
        "tests", all_events, playoff_days)


class FilterAndOwnership(unittest.TestCase):
    def test_legitimate_public_events(self):
        for name in ("Jets v Browns", "Live Concert", "Army-Navy Game presented by USAA",
                     "World Cup Soccer", "WWE WrestleMania", "Monster Jam"):
            with self.subTest(name=name):
                self.assertIsNone(fetch.exclusion_reason({"name": name}))

    def test_ancillary_listings(self):
        names = ("MetLife Stadium Tour", "MetLife Stadium VIP Tour", "Parking Pass",
                 "Season Tickets", "Individual Suite Ticket", "Suite Rental",
                 "Suite Package", "Hospitality Package", "VIP Package",
                 "Premium Seating", "Club Seating", "Club Access",
                 "Official Platinum")
        for name in names:
            with self.subTest(name=name):
                self.assertIsNotNone(fetch.exclusion_reason({"name": name}))
        self.assertIsNotNone(fetch.exclusion_reason({"name": "Example", "test": True}))

    def test_two_feed_ownership(self):
        playoff = (datetime.now(NY) + timedelta(days=40)).date()
        cases = (
            ("New York Jets v. Cleveland Browns", True),
            ("Bruce Springsteen", True),
            ("Army-Navy Game presented by USAA", True),
            ("World Cup Soccer", True),
            ("WWE WrestleMania", True),
            ("New York Giants vs Philadelphia Eagles", False),
            ("Buffalo Bills vs Miami Dolphins", False),
            ("Super Bowl LXI", False),
        )
        for i, (name, expected) in enumerate(cases):
            e = event(name, str(i), local=playoff - timedelta(days=1) if i == 0 else playoff)
            with self.subTest(name=name):
                self.assertEqual(cal.include_in_standard_calendar(e, {playoff}), expected)
        self.assertTrue(cal.include_in_standard_calendar(
            event("Giants Fan Fest"), {playoff}))

    def test_unusual_designations_and_attractions(self):
        self.assertFalse(cal.include_in_standard_calendar(
            event("NYG vs PHI", attractions=["New York Giants", "Philadelphia Eagles"]), set()))
        self.assertTrue(cal.include_in_standard_calendar(
            event("Buffalo Bills vs New York Jets"), set()))
        date=(datetime.now(NY)+timedelta(days=35)).date()
        self.assertFalse(cal.include_in_standard_calendar(
            event("Buffalo Bills vs Miami Dolphins", local=date), {date}))

    def test_ticketmaster_attraction_normalization(self):
        raw = {"id":"id", "name":"Match", "dates":{"status":{"code":"onsale"}},
            "_embedded":{"venues":[{"name":"MetLife Stadium", "city":{"name":"East Rutherford"},
                "state":{"stateCode":"NJ"}, "timezone":"America/New_York"}],
                "attractions":[{"id":"a", "name":"New York Jets", "classifications":[
                    {"segment":{"name":"Sports"},"genre":{"name":"Football"}}]}]}}
        normalized=fetch.normalize_event(raw)
        self.assertEqual(normalized["venue"]["city"],"East Rutherford")
        self.assertEqual(normalized["attractions"][0]["name"],"New York Jets")
        self.assertEqual(normalized["attractions"][0]["classifications"][0]["genre"],"Football")


class NamingAndTimes(unittest.TestCase):
    def test_away_home_conversion(self):
        e=event(attractions=["New York Jets", "Cleveland Browns"])
        self.assertEqual(cal.calendar_event_name(e), "Cleveland Browns @ New York Jets")
        e["name"]="Cleveland Browns at New York Jets"
        self.assertEqual(cal.calendar_event_name(e), "Cleveland Browns @ New York Jets")
        e["name"]="New York Jets @ Cleveland Browns"
        self.assertEqual(cal.calendar_event_name(e), "New York Jets @ Cleveland Browns")

    def test_neutral_site_promotional_title(self):
        e=event("Army-Navy Game presented by USAA",local=datetime(2026,12,12).date())
        self.assertEqual(cal.calendar_event_name(e),
            "Navy Midshipmen Football @ Army Black Knights Football")
        e["start"]["localDate"]="2027-12-12"
        self.assertEqual(cal.calendar_event_name(e), "Army-Navy Game presented by USAA")

    def test_soccer_conversion_without_wrestling_conversion(self):
        e=event("Club A vs Club B",genre="Soccer",attractions=["Club A","Club B"])
        self.assertEqual(cal.calendar_event_name(e),"Club B @ Club A")
        e=event("Wrestler A vs Wrestler B",genre="Wrestling")
        self.assertEqual(cal.calendar_event_name(e),e["name"])

    def test_duration_and_daylight_saving(self):
        for local, offset in ((datetime(2026,10,25).date(),"-0400"),
                              (datetime(2026,11,8).date(),"-0500")):
            e=event(local=local)
            start=cal.parse_utc_datetime(e["start"]["dateTime"])
            self.assertEqual(start.astimezone(NY).strftime("%z"), offset)
            self.assertEqual(cal.calculate_event_end(e,start)-start,timedelta(hours=3))
            concert=event("AC/DC",segment="Music",genre="Rock",local=local,hour=19)
            cstart=cal.parse_utc_datetime(concert["start"]["dateTime"])
            self.assertEqual(cal.calculate_event_end(concert,cstart).astimezone(NY).hour,23)
            other=event("Exhibit",segment="Miscellaneous",genre="Other",local=local)
            ostart=cal.parse_utc_datetime(other["start"]["dateTime"])
            self.assertEqual(cal.calculate_event_end(other,ostart)-ostart,timedelta(hours=4))

    def test_2026_njsiaa_multi_game_days(self):
        cases = (
            ("k7vGF_pMdJLcC", datetime(2026, 11, 28).date(),
             "20261128T150000Z", "20261129T030000Z"),
            ("k7vGF_pMdERcb", datetime(2026, 11, 29).date(),
             "20261129T170000Z", "20261130T020000Z"),
        )
        for ident, local_date, start, end in cases:
            e = event("2026 NJSIAA MetLife Stadium High School Football",
                      ident=ident, local=local_date, hour=12)
            for all_events in (False, True):
                with self.subTest(ident=ident, all_events=all_events):
                    lines = cal.build_event_lines(e, all_events=all_events)
                    self.assertIn(f"DTSTART:{start}", lines)
                    self.assertIn(f"DTEND:{end}", lines)

            # Other football events on the same date keep the normal duration.
            e["id"] = "another-football-event"
            e["name"] = "New York Jets v. Buffalo Bills"
            lines = cal.build_event_lines(e)
            base = datetime(local_date.year, local_date.month, local_date.day,
                            12, tzinfo=NY).astimezone(timezone.utc)
            self.assertIn(f"DTSTART:{cal.format_utc_datetime(base)}", lines)
            self.assertIn(f"DTEND:{cal.format_utc_datetime(base + timedelta(hours=3))}", lines)

    def test_future_njsiaa_multi_game_days(self):
        # Neither the Ticketmaster ID nor the calendar year is hard-coded.
        cases = (
            ("2027 NJSIAA MetLife Stadium High School Football",
             "njsiaa-2027-new-id", datetime(2027, 11, 27).date(), 10),
            ("2028 NJSIAA Football State Championships",
             "njsiaa-2028-new-id", datetime(2028, 12, 2).date(), 12),
            ("2030 NJSIAA State Football Finals",
             "njsiaa-2030-new-id", datetime(2030, 11, 30).date(), 9),
        )
        for name, ident, local_date, hour in cases:
            e = event(name, ident=ident, local=local_date, hour=hour)
            start = cal.parse_utc_datetime(e["start"]["dateTime"])
            with self.subTest(name=name):
                self.assertTrue(cal.is_njsiaa_championship_day(e))
                self.assertEqual(cal.calculate_event_end(e, start) - start,
                                 timedelta(hours=12))
                for all_events in (False, True):
                    lines = cal.build_event_lines(e, all_events=all_events)
                    self.assertIn(
                        f"DTSTART:{cal.format_utc_datetime(start)}", lines)
                    self.assertIn(
                        f"DTEND:{cal.format_utc_datetime(start + timedelta(hours=12))}",
                        lines)

                # An unconfirmed kickoff remains an all-day event.
                e["start"]["timeTBA"] = True
                lines = cal.build_event_lines(e)
                self.assertTrue(any(line.startswith("DTSTART;VALUE=DATE:")
                                    for line in lines))

    def test_njsiaa_rule_does_not_change_other_sports(self):
        examples = (
            ("2027 NJSIAA High School Wrestling Championships", "Wrestling"),
            ("2027 High School Football Championship", "Football"),
            ("2027 NJSIAA Football Regular Season v. Opponent", "Football"),
            ("New York Jets v. Buffalo Bills", "Football"),
        )
        for name, genre in examples:
            e = event(name, segment="Sports", genre=genre)
            start = cal.parse_utc_datetime(e["start"]["dateTime"])
            with self.subTest(name=name):
                self.assertFalse(cal.is_njsiaa_championship_day(e))
                self.assertEqual(cal.calculate_event_end(e, start) - start,
                                 timedelta(hours=3))

    def test_tba_all_day_location(self):
        e=event()
        e["start"]["timeTBA"]=True
        lines=cal.build_event_lines(e)
        self.assertTrue(any(s.startswith("DTSTART;VALUE=DATE:") for s in lines))
        self.assertIn("LOCATION:MetLife Stadium",lines)
        e["start"]["timeTBA"]=False
        e["start"]["noSpecificTime"]=True
        self.assertTrue(any(s.startswith("DTSTART;VALUE=DATE:") for s in cal.build_event_lines(e)))

    def test_stable_uid_on_reschedule(self):
        e=event()
        uid=cal.event_uid(e)
        e["name"]="Jets v Dolphins"
        e["start"]["localDate"]="2027-12-12"
        self.assertEqual(cal.event_uid(e),uid)
        self.assertNotEqual(uid,cal.event_uid(e,all_events=True))


class SourceResilience(unittest.TestCase):
    def test_retries_temporary_api_failure(self):
        bad=mock.Mock(status_code=503)
        good=mock.Mock(status_code=200)
        good.raise_for_status.return_value=None
        good.json.return_value={"ok":True}
        session=mock.Mock()
        session.get.side_effect=[bad,good]
        with mock.patch.object(fetch.time,"sleep") as sleep:
            self.assertEqual(fetch.api_get(session,"key","venues.json"),{"ok":True})
        self.assertEqual(session.get.call_count,2)
        sleep.assert_called_once()

    def test_missing_and_partial_pages_fail(self):
        failures=({}, {"_embedded":{"events":[]},"page":{"number":0,
            "totalPages":1,"totalElements":2}},
            {"_embedded":{"events":[{"id":"one"}]},
             "page":{"number":0,"totalPages":1,"totalElements":2}},
            {"_embedded":{"events":"malformed"},
             "page":{"number":0,"totalPages":1,"totalElements":1}})
        for response in failures:
            with self.subTest(response=response):
                with mock.patch.object(fetch,"api_get",return_value=response):
                    with self.assertRaises(RuntimeError):
                        fetch.fetch_events(mock.Mock(),"key","venue")

    def test_deduplicates_api_records(self):
        response={"_embedded":{"events":[{"id":"same"},{"id":"same"}]},
                  "page":{"number":0,"totalPages":1,"totalElements":2}}
        with mock.patch.object(fetch,"api_get",return_value=response):
            self.assertEqual(len(fetch.fetch_events(mock.Mock(),"key","venue")),1)

    def test_rejects_mass_disappearance_but_not_small_change(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"all.ics"
            events=[event(f"Band {i}",ident=str(i),segment="Music") for i in range(8)]
            snapshot(path,events,all_events=True)
            with self.assertRaises(RuntimeError):
                check_source.validate_source({"events":events[:2],"eventCount":2},path)
            check_source.validate_source({"events":events[:6],"eventCount":6},path)

    def test_rejects_source_duplicate_ids(self):
        with self.assertRaises(ValueError):
            check_source.validate_source({"events":[event(ident="x"),event(ident="x")],
                                          "eventCount":2},"not-found.ics")


class MonsterJamSchedule(unittest.TestCase):
    URL = "https://www.monsterjam.com/en-us/events/east-rutherford-nj/apr-24-2027-apr-24-2027/"
    INDEX = (
        '<a href="/en-us/events/newark-nj/jan-29-2027-jan-31-2027/">More Info</a>'
        '<a href="' + URL + '?x=1">More Info</a>'
        '<a href="' + URL + '">More Info</a>'
        '<a href="https://other.example/en-us/events/east-rutherford-nj/show/">Ignore</a>'
    )
    DETAIL = """
        <pre>[VenueName] =&gt; MetLife Stadium
        [TotalPerformances] => 1
        [PerformanceTime] => 2027-04-24T17:00:00
        [PitPartyStartTime] => 2027-04-24T12:30:00</pre>
        <h3>Schedule</h3><span>Day</span> Sat, Apr 24, 2027
        Pit Party 12:30PM Doors Open 3:00PM Trackside 04:00 PM
        <span>Start Time</span> 05:00 PM
    """
    BACKUP = (
        "BEGIN:VCALENDAR\r\nX-WR-CALNAME:Monster Jam — GreenFlag TV\r\n"
        "BEGIN:VEVENT\r\nSUMMARY:Monster Jam - East Rutherford\\, NJ: Day 1\r\n"
        "LOCATION:MetLife Stadium · East Rutherford\\, New\r\n  Jersey\r\n"
        "DTSTART;VALUE=DATE:20270424\r\nEND:VEVENT\r\n"
        "BEGIN:VEVENT\r\nSUMMARY:Monster Jam - Newark\r\n"
        "LOCATION:Prudential Center · Newark\r\nDTSTART:20270424T170000Z\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )

    def setUp(self):
        self.cutoff = datetime(2026, 12, 1).date()

    def test_official_discovery_and_dst_without_extras(self):
        with mock.patch.object(mj, "download", side_effect=[self.INDEX, self.DETAIL]) as get:
            shows, source = mj.checked_shows(self.cutoff)
        self.assertEqual(source, "official")
        self.assertEqual([c.args[1] for c in get.call_args_list], [mj.SCHEDULE, self.URL])
        self.assertEqual(len(shows), 1)
        self.assertEqual(shows[0]["start"]["dateTime"], "2027-04-24T21:00:00Z")
        self.assertIn("DTEND:20270425T000000Z", cal.build_event_lines(
            cal.merge_monster_jam([], shows, [])[0]))

    def test_different_year_multiple_performances_and_winter_offset(self):
        html = """Venue Information MetLife Stadium
        Day Sat, Jan 08, 2028 Start Time 1:00 PM
        Day Sat, Jan 08, 2028 Pit Party 2:00PM Start Time 07:30PM
        Day Sun, Jan 09, 2028 Start Time 12:00 PM"""
        with mock.patch.object(mj, "download", side_effect=[self.INDEX.replace("2027", "2028"), html]):
            shows = mj.fetch_shows(None, self.cutoff)
        self.assertEqual([s["start"]["dateTime"] for s in shows],
                         ["2028-01-08T18:00:00Z", "2028-01-09T00:30:00Z", "2028-01-09T17:00:00Z"])
        self.assertIn("2028", shows[0]["url"])

    def test_legitimate_empty_tour_stop_and_old_dates(self):
        self.assertEqual(mj.event_urls(self.INDEX.split("</a>")[0]), [])
        with mock.patch.object(mj, "download", side_effect=[self.INDEX, self.DETAIL]):
            self.assertEqual(mj.fetch_shows(None, datetime(2027, 5, 2).date()), [])

    def test_rejects_wrong_venue_changed_pages_and_partial_schedules(self):
        with self.assertRaises(ValueError):
            mj.event_urls("<html>Unable to display schedule</html>")
        for page in ("Venue Information MetLife Stadium Pit Party 1:00 PM",
                     self.DETAIL.replace("MetLife Stadium", "Some Other Arena"),
                     self.DETAIL.replace("=> 1", "=> 2"),
                     self.DETAIL.replace("05:00 PM", "06:00 PM")):
            with self.subTest(page=page), self.assertRaises(ValueError):
                mj.performance_times(page)

    def test_backup_uses_only_real_metlife_times(self):
        def starts(value):
            text = self.BACKUP.replace("DTSTART;VALUE=DATE:20270424", value)
            return mj.backup_shows(text, self.cutoff)
        self.assertEqual(starts("DTSTART:20270425T003000Z")[0]["start"],
                         {"localDate": "2027-04-24", "dateTime": "2027-04-25T00:30:00Z"})
        approx = self.BACKUP.replace("Day 1", "Day 1 (approx.)").replace(
            "DTSTART;VALUE=DATE:20270424", "DTSTART:20270424T160000Z")
        self.assertEqual(mj.backup_shows(approx, self.cutoff)[0]["start"], {"localDate": "2027-04-24"})
        with self.assertRaises(ValueError):
            mj.backup_shows(self.BACKUP[:-22], self.cutoff)

    def test_official_failure_uses_backup_then_protects_against_both_failures(self):
        with mock.patch.object(mj, "download", side_effect=[ValueError("403"), self.BACKUP]), \
                mock.patch("builtins.print"):
            shows, source = mj.checked_shows(self.cutoff)
        self.assertEqual(source, "backup")
        self.assertEqual(len(shows), 1)
        self.assertEqual(shows[0]["start"], {"localDate": "2027-04-24"})
        with mock.patch.object(mj, "download", return_value="<html>Unexpected</html>"):
            with mock.patch("builtins.print") as log:
                self.assertEqual(mj.checked_shows(self.cutoff), ([], "unavailable"))
                self.assertTrue(any("::warning" in call.args[0] for call in log.call_args_list))

    def test_bounded_retry(self):
        session = mock.Mock()
        session.get.side_effect = [mj.requests.Timeout(), mock.Mock(status_code=200, content=b"ok")]
        with mock.patch.object(mj.time, "sleep") as sleep:
            self.assertEqual(mj.download(session, mj.SCHEDULE), "ok")
        sleep.assert_called_once()
        self.assertEqual(session.get.call_count, 2)


class MonsterJamFeeds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.all = self.root / validate_ics.FEEDS[1]
        self.day = datetime.now(NY).date() + timedelta(days=70)
        self.url = mj.SITE + mj.CITY_PATH + "tour/"
        self.normal = event("Monster Energy AMA Supercross", "sx", local=self.day, genre="Motorsports")

    def show(self, hour=17):
        return mj.show(self.day, self.url, datetime.combine(
            self.day, datetime.min.time(), NY).replace(hour=hour))

    def tm(self, hour=17, ident="tm", status="onsale"):
        return event("Monster Jam® Stadium Championship Series", ident, genre="Motorsports",
                     local=self.day, hour=hour, status=status)

    def update(self, listings=(), shows=(), source="official"):
        with mock.patch.object(mj, "checked_shows", return_value=(list(shows), source)):
            items, offline = cal.add_monster_jam(
                [self.normal, *listings], self.all, datetime.now(NY).date() - timedelta(days=7))
        for i, name in enumerate(validate_ics.FEEDS):
            cal.generate_feed(items, self.root/name, "test", "test", bool(i), set(), offline)
        counts = validate_ics.validate_both(self.root)
        self.assertEqual(counts[0], counts[1])
        self.assertIn("SUMMARY:Monster Energy AMA Supercross", self.all.read_text())
        return cal.published_monster_jam(self.all)

    def test_source_handoff_same_uid_no_duplicate_in_either_subscription(self):
        first, = self.update(shows=[self.show()])
        original = self.all.read_bytes()
        again, = self.update(shows=[mj.show(self.day, mj.BACKUP_PAGE)], source="backup")
        self.assertEqual(self.all.read_bytes(), original)
        later, = self.update([self.tm(18)], [self.show()])
        self.assertEqual(first["key"], later["key"])
        self.assertEqual(later["id"], "tm")
        self.assertEqual(cal.event_sort_datetime(later).astimezone(NY).hour, 18)
        for name in validate_ics.FEEDS:
            body = (self.root/name).read_text()
            self.assertEqual(body.count(first["key"] + "@github-calendar"), 1)
            self.assertIn("URL:https://ticketmaster.com/event/tm", body)
            self.assertNotIn("X-METLIFE-MISSING-SINCE", body)
        after, = self.update([self.tm(19)], source="unavailable")
        self.assertEqual(again["key"], after["key"])

    def test_extra_show_does_not_renumber_first_and_no_ticket_products(self):
        first, = self.update(shows=[self.show(19)])
        early, late = self.update(
            [self.tm(19), self.tm(19, "dup")], [self.show(13), self.show(19)])
        self.assertEqual(first["key"], late["key"])
        early2, late2 = self.update([self.tm(20), self.tm(14, "early")], [self.show(13), self.show(19)])
        self.assertEqual([early["key"], late["key"]], [early2["key"], late2["key"]])
        self.assertEqual([early2["id"], late2["id"]], ["early", "tm"])

    def test_date_only_then_official_then_tm_with_unknown_time(self):
        a, = self.update(shows=[mj.show(self.day, mj.BACKUP_PAGE)], source="backup")
        self.assertIsNone(a["start"]["dateTime"])
        b, = self.update(shows=[self.show()])
        t = self.tm()
        t["start"] = {"localDate": self.day.isoformat(), "timeTBA": True}
        c, = self.update([t], [self.show()])
        self.assertEqual(a["key"], b["key"])
        self.assertEqual(b["key"], c["key"])
        self.assertEqual(b["start"], c["start"])

    def test_add_ons_and_cancellation_cannot_revive_a_show(self):
        for suffix in ("Pit Party", "Early Access", "Trackside", "Post-Show Meet & Greet",
                       "VIP Experience", "Total Access Pass"):
            with self.subTest(suffix=suffix):
                self.assertTrue(fetch.exclusion_reason({"name": "Monster Jam " + suffix}))
        self.assertIsNone(fetch.exclusion_reason({"name": "Monster Energy AMA Supercross"}))
        add_on = event("Pit Party", "pp", attractions=["Monster Jam"], local=self.day)
        self.update(shows=[self.show()])
        self.assertEqual(self.update([add_on, self.tm(status="cancelled")], [self.show()]), [])

    def test_changed_title_and_official_time(self):
        orig, = self.update(shows=[self.show()])
        changed, = self.update(shows=[self.show(19)])
        t = event("Stadium Championship Series East", "id", attractions=["Monster Jam"],
                  genre="Motorsports", local=self.day, hour=20)
        tm, = self.update([t], [self.show(19)])
        self.assertEqual(orig["key"], changed["key"])
        self.assertEqual(changed["key"], tm["key"])

    def test_known_ticketmaster_reschedule_with_lagging_source(self):
        original, = self.update([self.tm()], [self.show()])
        later = event("Monster Jam", "tm", local=self.day + timedelta(days=1))
        for _ in range(2):
            moved, = self.update([later], [self.show()])
            self.assertEqual(moved["key"], original["key"])
            self.assertEqual(cal.event_local_date(moved), self.day + timedelta(days=1))

    def test_separate_dates_and_partial_ticketmaster_coverage(self):
        other_date = mj.show(self.day + timedelta(days=1), mj.BACKUP_PAGE)
        a, b, c = self.update([self.tm(19)], [self.show(13), self.show(19), other_date])
        self.assertIsNone(a["id"])
        self.assertEqual(b["id"], "tm")
        self.assertIsNone(c["id"])
        self.assertEqual(len({a["key"], b["key"], c["key"]}), 3)

    def test_offline_keeps_future_show_even_after_48_hours(self):
        self.update(shows=[self.show()])
        stale = (datetime.now(timezone.utc)-timedelta(hours=72)).strftime("%Y%m%dT%H%M%SZ")
        for name in validate_ics.FEEDS:
            path = self.root/name
            path.write_bytes(path.read_bytes().replace(b"END:VEVENT", (
                "X-METLIFE-MISSING-SINCE:" + stale + "\r\nEND:VEVENT").encode()))
        self.assertEqual(len(self.update(source="unavailable")), 1)
        self.assertEqual(len(self.update()), 0)

    def test_ticketmaster_integrity_counts_only_actual_ids(self):
        normal = [event("Concert", ident=str(i), segment="Music") for i in range(4)]
        self.update(normal, [self.show()])
        payload = {"events": normal[:3], "eventCount": 3}
        check_source.validate_source(payload, self.all)
        self.update([*normal, self.tm()], [self.show()])
        with self.assertRaises(RuntimeError):
            check_source.validate_source(payload, self.all)
        check_source.validate_source({"events": normal[:3] + [self.tm()], "eventCount": 4}, self.all)

    def test_seven_day_retention_during_outage(self):
        self.day = datetime.now(NY).date() - timedelta(days=7)
        self.update(shows=[self.show()])
        self.assertEqual(len(self.update(source="unavailable")), 1)
        self.day -= timedelta(days=1)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"old.ics"
            snapshot(path, cal.merge_monster_jam([self.normal], [self.show()], []), True)
            cal.generate_feed([self.normal], path, "test", "test", True, set(), True)
            self.assertEqual(cal.published_monster_jam(path), [])


class RetentionAndICS(unittest.TestCase):
    def test_future_grace_does_not_churn_ics(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"all.ics"
            a=event(ident="missing")
            b=event(ident="still-here")
            snapshot(path,[a,b],all_events=True)
            snapshot(path,[b],all_events=True)
            once=path.read_bytes()
            self.assertIn(b"X-METLIFE-MISSING-SINCE",once)
            snapshot(path,[b],all_events=True)
            self.assertEqual(path.read_bytes(),once)
            snapshot(path,[a,b],all_events=True)
            self.assertNotIn(b"X-METLIFE-MISSING-SINCE",path.read_bytes())

    def test_cancelled_or_filtered_event_not_revived(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"all.ics"
            a=event(ident="x")
            b=event(ident="y")
            snapshot(path,[a,b],all_events=True)
            a["status"]="cancelled"
            snapshot(path,[a,b],all_events=True)
            self.assertNotIn("metlife-all-x@",path.read_text())

    def test_future_grace_expires(self):
        stale=(datetime.now(timezone.utc)-timedelta(hours=50)).strftime("%Y%m%dT%H%M%SZ")
        block=cal.build_event_lines(event(ident="x"),all_events=True)
        block.insert(-1,"X-METLIFE-MISSING-SINCE:"+stale)
        self.assertIsNone(cal.retain_temporarily_missing_upcoming(block,datetime.now(NY)))

    def test_seven_day_history_cache(self):
        today=datetime.now(NY).date()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"all.ics"
            recent=event("Recent Concert",ident="recent",segment="Music",
                         local=today-timedelta(days=3))
            old=event("Old Concert",ident="old",segment="Music",
                      local=today-timedelta(days=10))
            active=event(ident="active")
            snapshot(path,[recent,old,active],all_events=True)
            snapshot(path,[active],all_events=True)
            self.assertIn("metlife-all-recent@",path.read_text())
            self.assertNotIn("metlife-all-old@",path.read_text())

    def test_both_feeds_validate_and_catch_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d)
            events=[event(ident="jet"),event("Giants vs Eagles",ident="giant",
                 attractions=["New York Giants","Philadelphia Eagles"]),
                 event("AC/DC",ident="concert",segment="Music",genre="Rock")]
            snapshot(d/validate_ics.FEEDS[0],events,all_events=False)
            snapshot(d/validate_ics.FEEDS[1],events,all_events=True)
            self.assertEqual(validate_ics.validate_both(d),(2,3))
            path=d/validate_ics.FEEDS[0]
            path.write_bytes(path.read_bytes().replace(b"\r\n",b"\n"))
            with self.assertRaises(ValueError):
                validate_ics.validate_both(d)


if __name__ == "__main__":
    unittest.main()
