import os, sys, time, unittest
from concurrent.futures import Future, TimeoutError
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sports

def ev(home, away, state, name, hs, aw, date="2026-11-18T20:00Z", period=2, detail="FT"):
    return {"date": date, "status": {"period": period, "type": {"state": state, "name": name, "shortDetail": detail}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": str(hs), "team": {"displayName": home}},
                {"homeAway": "away", "score": str(aw), "team": {"displayName": away}}]}]}

class SportsTests(unittest.TestCase):
    def setUp(self):
        self.feed = {}
        self.enterContext(patch.object(sports, "get_json", side_effect=lambda url, ttl=600:
                                       self.feed.get("espn" if "espn" in url else "tsdb")))
        self.enterContext(patch.object(sports, "_search_sofa", return_value=[]))

    def test_finished_match_found_in_espn(self):
        self.feed["espn"] = {"events": [ev("Arsenal", "Chelsea", "post", "STATUS_FULL_TIME", 2, 1)]}
        r = sports.lookup("football", "Arsenal FC", "Chelsea", 1795032000)
        self.assertEqual((r["status"], r["home_score"], r["away_score"], r["swapped"]), ("Finished", 2, 1, False))
        self.assertTrue(r["source"].startswith("ESPN"))

    def test_cyrillic_names_and_swapped_order(self):
        self.feed["espn"] = {"events": [ev("Barcelona", "Real Madrid", "in", "STATUS_SECOND_HALF", 1, 1)]}
        r = sports.lookup("football", "\u0420\u0435\u0430\u043b \u041c\u0430\u0434\u0440\u0438\u0434", "\u0411\u0430\u0440\u0441\u0435\u043b\u043e\u043d\u0430")
        self.assertEqual(r["status"], "Live"); self.assertTrue(r["swapped"])

    def test_alias(self):
        self.feed["espn"] = {"events": [ev("Bayern Munich", "Borussia Dortmund", "pre", "STATUS_SCHEDULED", 0, 0)]}
        r = sports.lookup("football", "\u0411\u0430\u0432\u0430\u0440\u0438\u044f", "\u0411\u043e\u0440\u0443\u0441\u0441\u0438\u044f",
                          aliases={"\u0431\u0430\u0432\u0430\u0440\u0438\u044f": "Bayern Munich", "\u0431\u043e\u0440\u0443\u0441\u0441\u0438\u044f": "Borussia Dortmund"})
        self.assertEqual(r["status"], "Upcoming")

    def test_extra_time_and_postponed(self):
        self.feed["espn"] = {"events": [ev("Inter", "Milan", "post", "STATUS_FINAL_AET", 2, 1, period=4, detail="AET")]}
        self.assertTrue(sports.lookup("football", "Inter", "Milan")["extra_time"])
        self.feed["espn"] = {"events": [ev("Inter", "Milan", "post", "STATUS_POSTPONED", 0, 0)]}
        r = sports.lookup("football", "Inter", "Milan")
        self.assertEqual(r["status"], "Unknown"); self.assertTrue(r["postponed"])

    def test_wrong_teams_not_matched(self):
        self.feed["espn"] = {"events": [ev("Arsenal", "Chelsea", "post", "STATUS_FULL_TIME", 2, 1)]}
        self.feed["tsdb"] = None
        r = sports.lookup("football", "Aston Villa", "Everton")
        self.assertEqual(r["status"], "unresolved"); self.assertIsNone(r["source"])

    def test_thesportsdb_fallback(self):
        self.feed["espn"] = {"events": []}
        self.feed["tsdb"] = {"event": [{"strHomeTeam": "Zenit St Petersburg", "strAwayTeam": "Spartak Moscow",
                                         "strStatus": "Match Finished", "intHomeScore": "0", "intAwayScore": "0",
                                         "strTimestamp": "2026-11-18T16:00:00"}]}
        r = sports.lookup("football", "\u0417\u0435\u043d\u0438\u0442", "\u0421\u043f\u0430\u0440\u0442\u0430\u043a", 1795017600)
        self.assertEqual((r["status"], r["home_score"]), ("Finished", 0)); self.assertIn("TheSportsDB", r["source"])

    def test_recorded_live_espn_shape(self):
        # trimmed from the real ESPN response for 08.11.2026 (Brighton 2-0 Brentford, FT)
        self.feed["espn"] = {"events": [ev("Brighton & Hove Albion", "Brentford", "post", "STATUS_FULL_TIME", 2, 0,
                                            date="2026-11-08T14:00Z", period=2, detail="FT")]}
        r = sports.lookup("football", "Brighton", "Brentford", 1794146400)
        self.assertEqual((r["status"], r["home_score"], r["away_score"], r["extra_time"]), ("Finished", 2, 0, False))

    def test_recorded_live_tsdb_shape(self):
        # real TheSportsDB free-key response: Arsenal 2-1 Chelsea, strStatus FT
        self.feed["espn"] = {"events": []}
        self.feed["tsdb"] = {"event": [{"strTimestamp": "2026-09-06T15:30:00", "strHomeTeam": "Arsenal", "strAwayTeam": "Chelsea",
                                         "intHomeScore": "2", "intAwayScore": "1", "dateEvent": "2026-09-06", "strTime": "15:30:00",
                                         "strStatus": "FT", "strPostponed": "no"}]}
        r = sports.lookup("football", "\u0410\u0440\u0441\u0435\u043d\u0430\u043b", "\u0427\u0435\u043b\u0441\u0438", 1788708600)
        self.assertEqual((r["status"], r["home_score"], r["away_score"]), ("Finished", 2, 1))

    def test_no_teams(self):
        self.assertEqual(sports.lookup("football", None, None)["status"], "Unknown")


class SofaScoreTests(unittest.TestCase):
    day = datetime(2026, 11, 28, 15, tzinfo=timezone.utc)
    today = date(2026, 11, 29)
    captcha = "https://www.sofascore.com/captcha.html?redirectUrl=%2Fhandball"

    def setUp(self):
        self.original_search = sports._search_sofa
        self.cache = self.enterContext(patch.object(sports, "_sofa_cache", {}))
        self.search = self.enterContext(patch.object(sports, "_search_sofa", return_value=[]))

    def search_in_browser(self, *args, **kwargs):
        return sports._search_sofa_page(*args, time.monotonic() + 60, **kwargs)

    def test_browser_is_headless_by_default_and_visible_context_is_unconstrained(self):
        playwright = Mock()
        playwright.chromium.executable_path = "chromium"
        with (patch.object(sports.Path, "is_file", return_value=True), patch.object(sports.Path, "mkdir"),
              patch.object(sports, "_visible_profile", return_value=Path("dedicated")) as visible_profile):
            sports.launch_context(playwright)
            self.assertTrue(playwright.chromium.launch_persistent_context.call_args.kwargs["headless"])
            visible_profile.assert_not_called()
            sports.launch_context(playwright, headless=False, profile_path="dedicated")
            visible_profile.assert_called_once_with("dedicated")
            self.assertEqual(playwright.chromium.launch_persistent_context.call_args.args, ("dedicated",))
            options = playwright.chromium.launch_persistent_context.call_args.kwargs
            self.assertFalse(options["headless"])
            self.assertTrue(options["no_viewport"])
            self.assertEqual(options["args"], [
                "--start-maximized", "--window-position=100,100", "--disable-backgrounding-occluded-windows"])

    def test_visible_profile_reuses_its_own_directory(self):
        with TemporaryDirectory() as temp, patch.object(sports, "ROOT", Path(temp)):
            profile = sports._visible_profile(None)
            self.assertEqual(profile, Path(temp).resolve() / "chrome_profile")
            (profile / "Local State").touch()
            self.assertEqual(sports._visible_profile("./chrome_profile"), profile)

    def test_visible_profile_rejects_preexisting_chrome_directory(self):
        with TemporaryDirectory() as temp:
            existing = Path(temp) / "Local State"
            existing.write_text("profile data", encoding="utf-8")
            with self.assertRaisesRegex(sports.SofaBrowserError, "Do not use your everyday Chrome profile"):
                sports._visible_profile(temp)
            self.assertEqual(list(Path(temp).iterdir()), [existing])

    def test_headless_challenge_logs_instructions_and_returns_unresolved_without_waiting(self):
        page = Mock(url=self.captcha)
        page.goto.return_value.status = 200
        with (patch.object(sports, "_ensure_page", return_value=page),
              patch.object(self.search, "side_effect", self.search_in_browser),
              patch.object(sports, "_pw", {"show_browser": False}), self.assertLogs("tips", "WARNING") as logs):
            result = sports.lookup_sofascore("handball", "South Korea", "Kazakhstan", int(self.day.timestamp()))
        self.assertEqual(result["status"], "unresolved")
        self.assertIn("Set show_browser = true", result["detail"])
        self.assertIn("Cloudflare blocked", logs.output[0])
        page.wait_for_url.assert_not_called()
        page.goto.assert_not_called()
        page.keyboard.type.assert_not_called()

    def test_visible_challenge_waits_for_manual_verification_then_types_in_search_bar(self):
        page = Mock(url=self.captcha)
        page.goto.return_value.status = 200

        def user_completes_verification(matches, *, wait_until, timeout):
            self.assertFalse(matches(self.captcha))
            self.assertFalse(matches("https://example.com/"))
            self.assertTrue(matches(sports.SOFA_HOME))
            self.assertEqual(wait_until, "domcontentloaded")
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, sports.SOFA_VERIFICATION_TIMEOUT_MS)
            page.url = sports.SOFA_HOME

        page.wait_for_url.side_effect = user_completes_verification
        page.locator.return_value.first.count.return_value = 0
        trace = Mock()
        with patch.object(sports, "_visible_sofa_links", return_value=[]), self.assertLogs("tips", "WARNING"):
            box, before = sports.fill_sofa_search(page, "South Korea Kazakhstan", show_browser=True,
                                                  deadline=time.monotonic() + 60, trace=trace)
        self.assertEqual(before, set())
        page.wait_for_url.assert_called_once()
        page.goto.assert_not_called()
        page.locator.assert_called_once_with(sports.SOFA_FOCUSED_INPUT)
        page.keyboard.press.assert_called_once_with("Control+k")
        box.wait_for.assert_called_once()
        trace.assert_any_call("Opened SofaScore search with Ctrl+K.")
        page.keyboard.type.assert_called_once_with("South Korea Kazakhstan", delay=100)

    def test_search_overlay_falls_back_to_visible_trigger(self):
        from playwright.sync_api import TimeoutError as BrowserTimeout

        for fallback in ("search icon", '"Search Sofascore" label'):
            with self.subTest(fallback=fallback):
                page = Mock(url=sports.SOFA_HOME)
                box = page.locator.return_value.first
                box.count.return_value = 0
                box.wait_for.side_effect = [BrowserTimeout("shortcut did not focus an input"), None]
                icon = page.get_by_role.return_value.and_.return_value.first
                label = page.get_by_text.return_value.and_.return_value.first
                if fallback != "search icon":
                    icon.click.side_effect = BrowserTimeout("no visible icon")
                trace = Mock()
                with patch.object(sports, "_visible_sofa_links", return_value=[]):
                    sports.fill_sofa_search(page, "South Korea Kazakhstan", deadline=time.monotonic() + 15, trace=trace)
                page.keyboard.press.assert_called_once_with("Control+k")
                icon.click.assert_called_once()
                if fallback == "search icon":
                    label.click.assert_not_called()
                else:
                    label.click.assert_called_once()
                trace.assert_any_call(f"Opened SofaScore search with the {fallback}.")
                page.keyboard.type.assert_called_once_with("South Korea Kazakhstan", delay=100)
                page.goto.assert_not_called()

    def test_visible_challenge_timeout_is_unresolved(self):
        from playwright.sync_api import TimeoutError as BrowserTimeout

        page = Mock(url=self.captcha)
        page.goto.return_value.status = 200
        page.wait_for_url.side_effect = BrowserTimeout("manual verification timed out")
        with (patch.object(sports, "_ensure_page", return_value=page),
              patch.object(self.search, "side_effect", self.search_in_browser),
              patch.object(sports, "_pw", {"show_browser": True}), self.assertLogs("tips", "WARNING")):
            result = sports.lookup_sofascore("handball", "South Korea", "Kazakhstan", int(self.day.timestamp()))
        self.assertEqual((result["status"], result["detail"]),
                         ("unresolved", "Manual SofaScore verification did not complete in time."))
        page.keyboard.type.assert_not_called()
        page.goto.assert_not_called()

    def test_dropdown_selects_closest_two_team_match_of_the_requested_sport(self):
        label = "South Korea vs Kazakhstan"
        path = "/handball/match/south-korea-kazakhstan"
        exact = (f"{label}\nNov 28, 2026", f"{path}/closest", ())
        results = [
            ("South Korea vs Sweden", "/handball/match/south-korea-sweden/one", ("2026-11-29",)),
            ("South Korea U20 vs Kazakhstan", "/handball/match/south-korea-u20-kazakhstan/two", ("2026-11-29",)),
            (label, "/basketball/match/south-korea-kazakhstan/other-sport", ("2026-11-29",)),
            (label, f"{path}/old", ("2024-11-29",)),
            (label, f"{path}/too-early", ("2026-11-21",)),
            (f"{label}\n22.11.2026", f"{path}/earliest", ()),
            (label, f"{path}/unknown", ()),
            (label, f"{path}/future", ("2026-12-01",)),
            (f"{label}\nTomorrow", f"{path}/tomorrow", ()),
            exact,
        ]
        def select(links):
            return sports._exact_search_link(links, "handball", "South Korea (W)", "Kazakhstan (W)", None, self.today)
        self.assertEqual(select(results)[:2], results[8][:2])
        self.assertEqual(select(results[:6])[1], f"{path}/earliest")
        self.assertEqual(select(results[6:-1])[1], f"{path}/tomorrow")
        self.assertEqual(select(results[6:8])[1], f"{path}/unknown")
        self.assertIsNone(select(results[7:8]))

    def test_reserve_fixture_with_yesterday_label_and_unqualified_opponent(self):
        today = date(2026, 12, 1)
        start = int(datetime(2026, 11, 30, 12).timestamp())
        now = int(datetime(2026, 12, 1, 12).timestamp())
        home, away = "Sportivo San Lorenzo Reserves", "Sportivo Ameliano"
        provider_home, provider_away = "Sportivo San Lorenzo Reserve", "Sportivo Ameliano Reserve"
        row = (f"{provider_home} - {provider_away} (1:2) 11/30",
               "/football/match/sportivo-san-lorenzo-reserve-sportivo-ameliano-reserve/pair#id:56", ())
        self.assertEqual(sports._sofa_result_day(row[0], (), today), date(2026, 11, 30))
        self.assertEqual(sports._exact_search_link([row], "football", home, away, None, today)[:2], row[:2])
        self.search.return_value = sports._parse_sofa({"events": [{
            "id": 56, "startTimestamp": start, "status": {"type": "finished"},
            "homeTeam": {"name": provider_home}, "awayTeam": {"name": provider_away},
            "homeScore": {"display": 1}, "awayScore": {"display": 2},
        }]}, "football")
        result = sports.lookup_sofascore("football", home, away, now=now)
        self.assertTrue(result["fixture_verified"])
        self.assertEqual((result["status"], result["home_score"], result["away_score"]), ("Finished", 1, 2))
        self.assertEqual(sports.lookup_sofascore("football", "Sportivo San Lorenzo", away, now=now)["status"],
                         "unresolved")

    def test_squad_suffixes_normalize_without_matching_a_different_age_group(self):
        rank = sports._sofa_team_rank
        for suffix in ("reserve", "b", "ii"):
            with self.subTest(suffix=suffix):
                self.assertEqual(rank("san lorenzo reserves", f"san lorenzo {suffix}"), 4)
        self.assertEqual(rank("ameliano u21", "ameliano u 21"), 4)
        self.assertEqual(rank("ameliano u21", "ameliano u23"), 0)
        self.assertEqual(rank("ameliano reserve", "ameliano"), 0)

    def test_dropdown_dates_handle_scores_relative_labels_and_year_rollover(self):
        today = date(2026, 1, 1)
        for label, expected in (
            ("Club One - Club Two (2-2) 12/31", date(2025, 12, 31)),
            ("Club One - Club Two (2-2) Yesterday", date(2025, 12, 31)),
            ("Club One - Club Two (2-2) Today", today),
            ("Club One - Club Two (2-2) LIVE", today),
        ):
            with self.subTest(label=label):
                self.assertEqual(sports._sofa_result_day(label, (), today), expected)

    def test_dropdown_prefers_closest_current_time_and_keeps_first_ties(self):
        today = date(2026, 11, 29)
        now = int(datetime(2026, 11, 29, 12, tzinfo=timezone.utc).timestamp())
        path = "/football/match/team-one-team-two"

        def row(day, time, name):
            return ("Team One - Team Two", f"{path}/{name}", (f"{day}T{time}:00Z",))

        def select(*rows, **kwargs):
            return sports._exact_search_link(rows, "football", "Team One", "Team Two", None,
                                             today, now=now, **kwargs)

        yesterday_late = row("2026-11-28", "23:30", "yesterday")
        today_late = row("2026-11-29", "18:00", "today")
        self.assertEqual(select(yesterday_late, today_late)[:2], today_late[:2])

        earlier = row("2026-11-29", "10:00", "earlier")
        later = row("2026-11-29", "13:00", "later")
        self.assertEqual(select(earlier, later)[:2], later[:2])
        self.assertEqual(select(yesterday_late, today_late, start_day=date(2026, 11, 28))[:2], today_late[:2])
        numeric_later = ("Team One - Team Two", f"{path}/numeric", (
            str(int(datetime(2026, 11, 29, 13, tzinfo=timezone.utc).timestamp())),))
        self.assertEqual(select(earlier, numeric_later)[:2], numeric_later[:2])
        tied = row("2026-11-29", "13:00", "tied")
        self.assertEqual(select(later, tied)[:2], later[:2])

        undated = ("Team One - Team Two", f"{path}/undated", ())
        other_undated = ("Team One - Team Two", f"{path}/other-undated", ())
        self.assertEqual(select(undated, other_undated)[:2], undated[:2])

        requested = ("Team One - Team Two", f"{path}/requested#id:42", ("2026-11-28T23:00:00Z",))
        nearer = ("Team One - Team Two", f"{path}/nearer#id:43", ("2026-11-29T12:01:00Z",))
        self.assertEqual(select(nearer, requested, event_id=42)[:2], requested[:2])

    def test_closest_date_uses_visible_kickoff_or_calendar_day(self):
        now = int(datetime(2026, 11, 29, 20).timestamp())
        today = date(2026, 11, 29)
        early = ("Team One - Team Two Today • 10:00", "/football/match/team-one-team-two/early", ())
        late = ("Team One - Team Two Today • 19:30", "/football/match/team-one-team-two/late", ())
        tomorrow = ("Team One - Team Two Tomorrow", "/football/match/team-one-team-two/tomorrow", ())
        day_only = ("Team One - Team Two Today", "/football/match/team-one-team-two/day-only", ())

        def select(*rows):
            return sports._exact_search_link(rows, "football", "Team One", "Team Two", None, today, now=now)

        self.assertEqual(select(early, late)[:2], late[:2])
        self.assertEqual(select(tomorrow, day_only)[:2], day_only[:2])

    def test_search_waits_for_same_day_dropdown_rows_to_settle(self):
        now = int(datetime(2026, 11, 29, 12, tzinfo=timezone.utc).timestamp())
        first = ("Team One - Team Two", "/football/match/team-one-team-two/first",
                 ("2026-11-29T16:00:00Z",))
        nearer = ("Team One - Team Two", "/football/match/team-one-team-two/nearer",
                  ("2026-11-29T12:30:00Z",))
        page, box = Mock(), Mock()

        def collect(_page, _box, _before, *, deadline, ready):
            self.assertFalse(ready([first]))
            self.assertFalse(ready([first, nearer]))
            self.assertTrue(ready([first, nearer]))
            return page, [first, nearer]

        with (patch.object(sports, "_ensure_page", return_value=page),
              patch.object(sports, "fill_sofa_search", return_value=(box, [])),
              patch.object(sports, "wait_for_sofa_results", side_effect=collect),
              patch.object(sports, "_open_sofa_result", return_value=[{"event_id": 1}]) as open_result,
              patch.object(sports.time, "monotonic", side_effect=[0.0, 0.2, 1.3, 1.3])):
            result = sports._search_sofa_page("football", "Team One", "Team Two", None, date(2026, 11, 29),
                                              None, 2.0, now=now)

        self.assertEqual(result, [{"event_id": 1}])
        self.assertEqual(open_result.call_args.args[2][:2], nearer[:2])

    def test_search_waits_for_requested_next_day_dropdown_rows_to_settle(self):
        now = int(datetime(2026, 11, 29, 12, tzinfo=timezone.utc).timestamp())
        tomorrow = date(2026, 11, 30)
        row = ("Team One - Team Two Tomorrow", "/football/match/team-one-team-two/tomorrow", ())
        page, box = Mock(), Mock()

        def collect(_page, _box, _before, *, deadline, ready):
            self.assertFalse(ready([row]))
            self.assertFalse(ready([row]))
            self.assertTrue(ready([row]))
            return page, [row]

        with (patch.object(sports, "_ensure_page", return_value=page),
              patch.object(sports, "fill_sofa_search", return_value=(box, [])),
              patch.object(sports, "wait_for_sofa_results", side_effect=collect),
              patch.object(sports, "_open_sofa_result", return_value=[{"event_id": 1}]) as open_result,
              patch.object(sports.time, "monotonic", side_effect=[0.0, 0.2, 1.3, 1.3])):
            result = sports._search_sofa_page("football", "Team One", "Team Two", None, date(2026, 11, 29),
                                              None, 2.0, start_day=tomorrow, now=now)

        self.assertEqual(result, [{"event_id": 1}])
        self.assertEqual(open_result.call_args.args[2][:2], row[:2])

    def test_exact_old_and_undated_rows_require_both_teams(self):
        path = "/football/match/other-slug/pair"
        label = "Hapoel Ashkelon - Hapoel Bnei Kuseife (2-2)"
        old = (f"{label} 10/29", f"{path}#id:10", ())
        today = (f"{label} Today", f"{path}#id:20", ())
        undated = (label, f"{path}#id:30", ())
        alias = ("H. Ashkelon - Hapoel Bnei Kuseife", f"{path}#id:40", ())

        def select(*rows, **kwargs):
            return sports._exact_search_link(rows, "football", "Hapoel Ashkelon", "Hapoel Bnei Kuseife",
                                             None, self.today, **kwargs)

        self.assertEqual(select(old)[:2], old[:2])
        self.assertEqual(select(undated)[:2], undated[:2])
        self.assertIsNone(select(alias))
        self.assertEqual(select(undated, (label, f"{path}#id:31", ()))[:2], undated[:2])
        self.assertEqual(select(today, old)[:2], today[:2])
        self.assertEqual(select(today, old, start_day=date(2026, 10, 29))[:2], old[:2])

    def test_old_exact_match_can_verify_and_cache_but_old_abbreviated_match_cannot(self):
        now = int(self.day.timestamp())
        event = {"home": "Hapoel Ashkelon", "away": "Hapoel Bnei Kuseife", "event_id": 42,
                 "start": now - 30 * 86400, "sport": "football", "women": False,
                 "status": "Finished", "home_score": 2, "away_score": 2}
        self.search.return_value = [event]
        exact = ("football", event["home"], event["away"])
        self.assertTrue(sports.lookup_sofascore(*exact, now=now)["fixture_verified"])
        self.assertTrue(sports.lookup_sofascore(*exact, start_ts=event["start"], now=now + 1)["fixture_verified"])
        self.search.assert_called_once()
        self.assertEqual(sports.lookup_sofascore("football", "H. Ashkelon", event["away"], now=now)["status"],
                         "unresolved")
        self.assertEqual(sports.lookup_sofascore(*exact, start_ts=now, now=now)["status"], "unresolved")
        self.search.return_value = [dict(event, event_id=43, start=now)]
        self.assertEqual(sports.lookup_sofascore(*exact, now=now)["event_id"], 43)

    def test_dropdown_accepts_abbreviation_and_exact_distinctive_team_word(self):
        path = "/football/match/h-ashkelon-kuseife/pair#id:42"
        row = ("H. Ashkelon vs Kuseife (2:2) Live", "/football/match/other-slug/pair#id:42", ())
        full_opponent = (row[0].replace("vs Kuseife", "vs Hapoel Bnei Kuseife"), *row[1:])
        slug_only = ("Live", path, ())
        def select(*rows):
            return sports._exact_search_link(rows, "football", "Hapoel Ashkelon", "Hapoel Bnei Kuseife",
                                            None, self.today)
        self.assertEqual(select(row)[:2], row[:2])
        self.assertEqual(select(full_opponent)[:2], full_opponent[:2])
        self.assertEqual(select(slug_only)[:2], slug_only[:2])
        for label, slug in (("M. Ashkelon", "m-ashkelon"), ("H. Ashkelon U19", "h-ashkelon-u19"),
                            ("H. Ashkelon Town", "h-ashkelon-town")):
            with self.subTest(label=label):
                self.assertIsNone(select((f"{label} vs Kuseife Live", f"/football/match/{slug}-kuseife/pair", ())))
        self.assertIsNone(select(("Ashkelon vs Kuseife Live", "/football/match/ashkelon-kuseife/pair", ())))
        exact = ("Hapoel Ashkelon vs Hapoel Bnei Kuseife Live",
                 "/football/match/hapoel-ashkelon-hapoel-bnei-kuseife/exact#id:43", ())
        self.assertEqual(select(row, exact)[:2], exact[:2])

    def test_opened_live_fixture_verifies_abbreviated_teams_in_reverse_order(self):
        now = int(self.day.timestamp())
        self.search.return_value = sports._parse_sofa({"events": [{
            "id": 42, "startTimestamp": now - 2 * 3600, "status": {"type": "inprogress"},
            "homeTeam": {"name": "Kuseife"}, "awayTeam": {"name": "H. Ashkelon"},
            "homeScore": {"display": 2}, "awayScore": {"display": 2},
        }]}, "football")
        result = sports.lookup_sofascore("football", "Hapoel Ashkelon", "Hapoel Bnei Kuseife", now=now)
        self.assertTrue(result["fixture_verified"])
        self.assertTrue(result["swapped"])
        self.assertEqual((result["status"], result["home_score"], result["away_score"]), ("Live", 2, 2))

    def test_dropdown_accepts_abb_when_real_oruro_matches(self):
        path = "/football/match/cdt-real-oruro-academia-de-balompie-boliviano/pair#id:56"
        row = ("CDT Real Oruro - Academia de Balompié Boliviano\nToday", path, ())

        def select(home, away):
            return sports._exact_search_link([row], "football", home, away, None, self.today)

        self.assertEqual(select("Real Oruro", "ABB")[:2], row[:2])
        self.assertEqual(select("Real Oruro", "Academia de Balompié")[:2], row[:2])
        self.assertIsNone(select("Real Oruro", "ABC"))
        self.assertIsNone(select("Oruro", "ABB"))
        self.assertIsNone(select("Real Oruro U19", "ABB"))

    def test_opened_fixture_verifies_abb_against_full_team_name(self):
        now = int(self.day.timestamp())
        self.search.return_value = sports._parse_sofa({"events": [{
            "id": 56, "startTimestamp": now, "status": {"type": "inprogress"},
            "homeTeam": {"name": "CDT Real Oruro"}, "awayTeam": {"name": "Academia de Balompié Boliviano"},
            "homeScore": {"display": 1}, "awayScore": {"display": 2},
        }]}, "football")
        result = sports.lookup_sofascore("football", "Real Oruro", "ABB", now=now)
        self.assertTrue(result["fixture_verified"])
        self.assertEqual((result["status"], result["home_score"], result["away_score"]), ("Live", 1, 2))

    def test_dropdown_click_keeps_early_event_response_with_abbreviated_team(self):
        now = int(self.day.timestamp())
        href = "/football/match/hapoel-ashkelon-hapoel-bnei-kuseife/pair#id:42"
        canonical = sports.SOFA_HOME.rstrip("/") + "/football/match/h-ashkelon-hapoel-bnei-kuseife/pair#id:42"
        row = ("Hapoel Ashkelon - Hapoel Bnei Kuseife\nToday", href, ())
        page = Mock(url=sports.SOFA_HOME)
        callbacks = {}
        page.on.side_effect = lambda name, callback: callbacks.update({name: callback})
        request = Mock(url=sports.SOFA_HOME + "api/v1/event/42?locale=en")
        request.response.return_value.ok = True
        request.response.return_value.json.return_value = {"event": {
            "id": 42, "startTimestamp": now - 2 * 3600, "status": {"type": "finished"},
            "homeTeam": {"name": "H. Ashkelon"}, "awayTeam": {"name": "Hapoel Bnei Kuseife"},
            "homeScore": {"display": 2}, "awayScore": {"display": 2},
        }}

        def open_link(**_kwargs):
            callbacks["request"](request)
            callbacks["requestfinished"](request)
            page.url = canonical

        page.locator.return_value.first.click.side_effect = open_link
        def wait_for_url(predicate, **_kw):
            self.assertFalse(predicate(canonical.replace("#id:42", "#id:43")))
            self.assertTrue(predicate(page.url))

        page.wait_for_url.side_effect = wait_for_url
        with (patch.object(sports, "_ensure_page", return_value=page),
              patch.object(sports, "fill_sofa_search", return_value=(Mock(), set())),
              patch.object(sports, "wait_for_sofa_results", return_value=(page, [row])),
              patch.object(self.search, "side_effect", self.search_in_browser)):
            result = sports.lookup_sofascore("football", "Hapoel Ashkelon", "Hapoel Bnei Kuseife", now=now)
        self.assertEqual((result["status"], result["home_score"], result["away_score"]), ("Finished", 2, 2))
        self.assertEqual(result["match_url"], canonical)
        self.assertTrue(result["fixture_verified"])
        page.locator.return_value.first.click.assert_called_once()
        page.keyboard.press.assert_not_called()

    def test_screenshot_team_spellings_match_undated_dropdown_rows(self):
        for sport, short, canonical, opponent in (
            ("basketball", "Nagariya", "Ironi Nahariya", "Elitzur Netanya"),
            ("esports", "АВТ", "ABT", "Tulpar"),
        ):
            with self.subTest(sport=sport):
                row = (f"{canonical} - {opponent} (1:2)", f"/{sport}/match/other-slug/pair#id:56", ())
                self.assertEqual(
                    sports._exact_search_link([row], sport, short, opponent, None, self.today)[:2], row[:2])
                self.assertEqual(sports._sofa_event_names(short, canonical, None, False)[0],
                                 sports._sofa_name(canonical))

    def test_counter_strike_category_matches_esports_rows_and_canonical_cache(self):
        now = int(datetime(2026, 11, 29, 12, tzinfo=timezone.utc).timestamp())
        row = ("Sangal - Iberian Soul Today", "/esports/match/sangal-iberian-soul/pair", ())
        selected = sports._exact_search_link([row], "Counter-Strike", "Sangal Esports", "Iberian Soul",
                                             None, date(2026, 11, 29))
        self.assertEqual(selected[:2], row[:2])
        wrong_opponent = ("Sangal - Iberian Team Today", "/esports/match/sangal-iberian-team/pair", ())
        self.assertIsNone(sports._exact_search_link([wrong_opponent], "Counter-Strike", "Sangal Esports",
                                                    "Iberian Soul", None, date(2026, 11, 29)))

        self.search.return_value = [{"home": "Sangal", "away": "Iberian Soul", "event_id": 57,
                                     "start": now, "sport": "esports", "women": False,
                                     "status": "Live", "home_score": 0, "away_score": 0}]
        result = sports.lookup_sofascore("Counter-Strike", "Sangal Esports", "Iberian Soul", now=now,
                                         time_assumed=True)
        self.assertTrue(result["fixture_verified"])
        self.assertEqual(result["sport"], "esports")
        cached = sports.lookup_sofascore("esports", "Sangal", "Iberian Soul", now=now, time_assumed=True)
        self.assertEqual(cached["event_id"], 57)
        self.search.assert_called_once()

        with (patch.object(sports, "espn_events") as espn,
              patch.object(sports, "tsdb_events") as tsdb,
              patch.object(sports, "lookup_sofascore", return_value={"status": "Live"}) as lookup_sofa):
            sports.lookup("Counter-Strike", "Sangal Esports", "Iberian Soul", now=now)
        espn.assert_not_called()
        tsdb.assert_not_called()
        self.assertEqual(lookup_sofa.call_args.args[0], "esports")

    def test_opened_cached_fixture_fetches_only_the_selected_event_id(self):
        href = "/football/match/hapoel-ashkelon-hapoel-bnei-kuseife/pair#id:42"
        url = sports.SOFA_HOME.rstrip("/") + href
        page = Mock(url=url)
        page.locator.return_value.first.evaluate.return_value = True
        page.request.get.return_value.ok = True
        page.request.get.return_value.json.return_value = {"event": {
            "id": 42, "status": {"type": "finished"},
            "homeTeam": {"name": "H. Ashkelon"}, "awayTeam": {"name": "Hapoel Bnei Kuseife"},
            "homeScore": {"display": 2}, "awayScore": {"display": 2},
        }}
        event, = sports._open_sofa_result(page, page, ("Today", href, url, "football"),
                                         time.monotonic() + 5, show_browser=False)
        page.request.get.assert_called_once()
        self.assertEqual(page.request.get.call_args.args, (sports.SOFA_HOME + "api/v1/event/42",))
        self.assertEqual((event["event_id"], event["home"], event["status"]), (42, "H. Ashkelon", "Finished"))

    def test_scored_dropdown_label_matches_punctuation_and_live_date(self):
        path = "/football/match/not-the-team-slugs"
        older = ("Philippine Army – Mendiola FC (1:2) Yesterday", f"{path}/old", ())
        for date_text in ("Today", "LIVE"):
            with self.subTest(date_text=date_text):
                label = f"Mendiola FC - Philippine Army (7:1) {date_text} Philippines Football League"
                row = (label, f"{path}/current", ("2024-09-14",))
                result = sports._exact_search_link([older, row], "football", "Mendiola/FC",
                                                   "Philippine—Army", None, self.today)
                self.assertEqual(result[1], row[1])
        self.assertEqual(sports._sofa_result_day(
            "Mendiola FC - Philippine Army (0:1) 11/22/2026", (), self.today), date(2026, 11, 22))

    def test_missing_search_bar_saves_screenshot_without_reloading(self):
        from playwright.sync_api import TimeoutError as BrowserTimeout

        page = Mock(url=sports.SOFA_HOME)
        page.locator.return_value.first.count.return_value = 0
        page.locator.return_value.first.wait_for.side_effect = BrowserTimeout("search field is missing")
        with self.assertLogs("tips", "WARNING"), self.assertRaisesRegex(sports.SofaBrowserError, "not reloaded"):
            sports.fill_sofa_search(page, "South Korea Kazakhstan", deadline=time.monotonic() + 15)
        self.assertEqual(page.screenshot.call_args.kwargs["path"].name, "debug_no_searchbar.png")
        page.keyboard.type.assert_not_called()
        page.goto.assert_not_called()
        page.reload.assert_not_called()

    def test_search_page_failure_returns_unresolved(self):
        self.search.side_effect = sports.SofaBrowserError("Result page timed out.")
        result = sports.lookup_sofascore("handball", "South Korea", "Kazakhstan", int(self.day.timestamp()))
        self.assertEqual((result["status"], result["detail"]), ("unresolved", "Result page timed out."))
        self.search.assert_called_once()

    def test_browser_does_not_click_an_unrelated_dropdown_result(self):
        page, box, dropdown = Mock(), Mock(), Mock()
        wrong = [("South Korea vs Sweden", "/handball/match/south-korea-sweden/one", ("2026-11-29",))]
        with (patch.object(sports, "_ensure_page", return_value=page),
              patch.object(sports, "fill_sofa_search", return_value=(box, set())) as fill,
              patch.object(sports, "wait_for_sofa_results", return_value=(dropdown, wrong))):
            self.assertEqual(sports._search_sofa_page(None, "South-Korea (W)", "Kazakhstan (W)", None,
                                                     self.today, None, time.monotonic() + 60), [])
        self.assertEqual(fill.call_args.args, (page, "South Korea Kazakhstan"))
        dropdown.locator.assert_not_called()

    def test_missing_playwright_and_chromium_fail_at_startup(self):
        with patch.dict(sys.modules, {"playwright.sync_api": None}), patch.object(sports, "_pw", {"page": None}):
            with self.assertRaisesRegex(sports.SofaBrowserError, "Playwright не установлен"):
                sports.warm_up()
        with patch.object(sports.Path, "is_file", return_value=False):
            class Browser:
                class chromium:
                    executable_path = "missing"
            with self.assertRaisesRegex(sports.SofaBrowserError, "playwright install chromium"):
                sports.launch_context(Browser())

    def test_browser_failure_never_pauses_next_search(self):
        failed = Future()
        failed.set_exception(TimeoutError())
        succeeded = Future()
        succeeded.set_result([{"event_id": 1}])
        with patch.object(sports._pw_ex, "submit", side_effect=[failed, succeeded]):
            with self.assertLogs("tips", "WARNING"), self.assertRaisesRegex(sports.SofaBrowserError, "60-second search limit"):
                self.original_search("basketball", "Mongolia", "Malaysia", None, self.today, None)
            self.assertEqual(self.original_search("basketball", "Mongolia", "Malaysia", None, self.today, None), [{"event_id": 1}])

    def test_empty_dropdown_is_unresolved_after_one_search(self):
        result = sports.lookup_sofascore(None, "Mongolia", "Malaysia", now=int(self.day.timestamp()), time_assumed=True)
        self.assertEqual((result["status"], result["source"]), ("unresolved", None))
        self.search.assert_called_once_with(None, "Mongolia", "Malaysia", None, self.day.date(), None,
                                            start_day=None, now=int(self.day.timestamp()))

    def test_handball_women_match_bare_team_names_only_with_tournament_evidence(self):
        start = int(self.day.timestamp())
        data = {"events": [{"id": 42, "startTimestamp": start, "status": {"type": "finished"},
                            "homeTeam": {"name": "South Korea"}, "awayTeam": {"name": "Kazakhstan"},
                            "homeScore": {"current": 34}, "awayScore": {"current": 20},
                            "tournament": {"uniqueTournament": {"name": "Asian Women's Handball Championship"}}}]}
        self.search.return_value = sports._parse_sofa(data, "handball")
        r = sports.lookup_sofascore(None, "South Korea (W)", "Kazakhstan (W)", start + 14 * 86400,
                                   now=start, time_assumed=True)
        self.assertEqual((r["status"], r["home_score"], r["away_score"]), ("Finished", 34, 20))
        r = sports.lookup_sofascore(None, "South Korea (W)", "Kazakhstan (W)", start + 14 * 86400, now=start)
        self.assertEqual(r["status"], "unresolved")
        self.cache.clear()
        data["events"][0].pop("tournament")
        self.search.return_value = sports._parse_sofa(data, "handball")
        r = sports.lookup_sofascore(None, "South Korea (W)", "Kazakhstan (W)", start, now=start)
        self.assertEqual(r["status"], "unresolved")

    def test_opened_match_ignores_other_event_responses_and_uses_displayed_score(self):
        path = "/football/match/mendiola-philippine-army/pair#id:42"
        page = Mock(url=sports.SOFA_HOME)
        link = page.locator.return_value.first
        link.evaluate.return_value = True
        callbacks = {}
        page.on.side_effect = lambda name, callback: callbacks.update({name: callback})

        def got_event(request_id, payload_id, score, *, started=True, display=None):
            request = Mock(url=f"https://www.sofascore.com/api/v1/event/{request_id}")
            h, a = ({"current": v} for v in score)
            if display:
                h["display"], a["display"] = display
            request.response.return_value.ok = True
            request.response.return_value.json.return_value = {"event": {
                "id": payload_id, "status": {"type": "finished"},
                "homeTeam": {"name": "Mendiola FC"}, "awayTeam": {"name": "Philippine Army"},
                "homeScore": h, "awayScore": a}}
            if started:
                callbacks["request"](request)
            callbacks["requestfinished"](request)
            return request.response.return_value

        def open_link(**_kwargs):
            page.url = sports.SOFA_HOME.rstrip("/") + path
            stale = got_event(42, 42, (7, 1), started=False)
            wrong_fixture = got_event(7, 7, (7, 1))
            got_event(42, 7, (7, 1))
            got_event(42, 42, (7, 1), display=(0, 1))
            stale.json.assert_not_called()
            wrong_fixture.json.assert_not_called()

        link.click.side_effect = open_link
        match = ("Mendiola FC - Philippine Army (7:1) Today", path, sports.SOFA_HOME.rstrip("/") + path, "football")
        event, = sports._open_sofa_result(page, page, match, time.monotonic() + 5, show_browser=False)
        self.assertEqual((event["event_id"], event["home_score"], event["away_score"]), (42, 0, 1))
        self.assertEqual(event["match_url"], match[2])

    def test_cache_reuses_normalized_pair_and_respects_expiry_and_event_identity(self):
        start = int(self.day.timestamp())
        event = {"home": "Mendiola FC", "away": "Philippine Army", "event_id": 42, "start": start,
                 "sport": "football", "women": False, "status": "Finished", "home_score": 0, "away_score": 1}
        self.search.return_value = [event]
        with patch.object(sports.time, "monotonic", return_value=1000) as clock:
            result = sports.lookup_sofascore(None, "Mendiola FC", "Philippine Army", now=start)
            self.assertEqual(result["event_id"], 42)
            clock.return_value += 100
            result = sports.lookup_sofascore("football", "Philippine–Army", "Mendiola/FC", now=start + 100)
            self.assertTrue(result["swapped"])
            self.assertEqual(result["checked_at"], start)
            self.search.assert_called_once()
            different = sports.lookup_sofascore("football", "Mendiola FC", "Philippine Army", now=start, event_id=88)
            self.assertEqual(different["status"], "unresolved")
            clock.return_value = 4601
            self.search.return_value = [dict(event, home_score=1)]
            result = sports.lookup_sofascore("football", "Mendiola FC", "Philippine Army", now=start + 3601)
            self.assertEqual((result["home_score"], result["checked_at"]), (1, start + 3601))
            self.assertEqual(self.search.call_count, 3)

    def test_live_cache_refreshes_without_caching_a_final_score_that_is_missing(self):
        start = int(self.day.timestamp())
        event = {"home": "Mendiola FC", "away": "Philippine Army", "event_id": 42, "start": start,
                 "sport": "football", "women": False, "status": "Live", "home_score": 0, "away_score": 1}
        self.search.side_effect = [[event], [dict(event, status="Finished", home_score=None)],
                                   [dict(event, status="Finished")]]
        def lookup(offset):
            return sports.lookup_sofascore("football", "Mendiola FC", "Philippine Army", now=start + offset)
        with patch.object(sports.time, "monotonic", return_value=1000) as clock:
            self.assertEqual(lookup(0)["status"], "Live")
            clock.return_value += 30
            self.assertEqual(lookup(30)["status"], "Live")
            self.search.assert_called_once()
            clock.return_value += 31
            self.assertIsNone(lookup(61)["home_score"])
            self.assertEqual(lookup(62)["home_score"], 0)
            self.assertEqual(self.search.call_count, 3)

if __name__ == "__main__":
    unittest.main()
