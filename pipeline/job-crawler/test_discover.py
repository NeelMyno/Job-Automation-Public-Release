#!/usr/bin/env python3
"""
Offline tests for discover.py: NO network. Runs discover.py's own selftest (URL parsing for all
supported ATSes, the sweep, --urls, --company, --queries and the safe boards.yaml append, all against
synthetic fixtures and a fake HTTP layer), plus a few extra edge cases.

Run:  python3 test_discover.py
"""
import io, sys, unittest, urllib.request
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile

try:
    import yaml  # noqa: F401
except ImportError:
    sys.exit("These tests need the PyYAML package, which is missing. Install it with: python3 -m pip install PyYAML")

import discover as D


class NoNetwork(unittest.TestCase):
    def setUp(self):
        self._real = urllib.request.urlopen
        urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used"))

    def tearDown(self):
        urllib.request.urlopen = self._real


class TestDiscover(NoNetwork):
    def test_builtin_selftest(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(D._selftest(), 0)

    def test_slug_is_url_safe(self):
        self.assertEqual(D.canon_slug("Anthos Capital"), "Anthos%20Capital")
        self.assertIsNone(D.canon_slug(""))
        self.assertIsNone(D.canon_slug("x" * 200))

    def test_user_rows_never_rewritten(self):
        p = Path(tempfile.mkdtemp()) / "boards.yaml"
        original = "# mine\nboards:\n  - {company: \"Initech\", ats: lever, slug: \"initech\", note: keep}\n"
        p.write_text(original)
        ok, _ = D.append_rows(p, [{"company": "Mirror", "ats": "ashby", "slug": "mirror",
                                   "source": "discover:urls", "added": "2099-01-01"}])
        self.assertTrue(ok)
        self.assertTrue(p.read_text().startswith(original))
        _, rows = D.read_boards(p)
        self.assertEqual(rows[0]["note"], "keep")
        self.assertEqual(rows[1]["source"], "discover:urls")

    def test_dedupe_is_case_insensitive(self):
        rows = [{"company": "A", "ats": "lever", "slug": "Northwind"}]
        self.assertIn(D.board_key("lever", "northwind"), D.existing_keys(rows))

    def test_probe_reports_dead_and_empty(self):
        http = D.FakeHttp({"api.lever.co/v0/postings/empty": [], "api.lever.co/v0/postings/gone": 404})
        self.assertEqual(D.probe("lever", "empty", http)["status"], "empty")
        self.assertEqual(D.probe("lever", "gone", http)["status"], "dead")
        self.assertEqual(D.probe("lever", "boom", D.FakeHttp({"api.lever.co": 500}), sleep=lambda s: None)["status"], "error")

    def test_polymer_reads_every_page_before_calling_a_board_no_match(self):
        class Paged:
            def get_json(self, url):
                page = int(url.rsplit("=", 1)[1])
                return {"items": [{"title": "Forklift Driver" if page == 2 else "Baker", "display_location": "Ohio, USA"}],
                        "meta": {"count": 2, "is_last": page == 2}}
        res = D._probe_once("polymer", "acme", Paged(), F={"include_titles": ["forklift driver"]})
        self.assertEqual((res["status"], res["count"], res["titles"]), ("live", 2, ["Baker", "Forklift Driver"]))


class TestTimeBudget(NoNetwork):
    def test_deadline_reaches_every_http_read(self):
        clock = D.FakeClock()
        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), clock=clock, F={"include_titles": ["x"]})
        seen = []

        def fake_read(req, timeout, **kw):
            seen.append(kw)
            return "{}"
        ctx.deadline = 120.0
        with mock.patch.object(D, "read_url", fake_read):
            ctx.http.get_json("https://api.lever.co/v0/postings/acme?mode=json")
        self.assertEqual(seen[0]["deadline"], 120.0)
        self.assertIs(seen[0]["clock"], clock)

    def test_probe_stops_retrying_when_time_is_short(self):
        waits = []
        r = D.probe("lever", "boom", D.FakeHttp({"api.lever.co": 500}), sleep=waits.append, left=lambda: 1.0)
        self.assertEqual(r["status"], "error")
        self.assertEqual(waits, [])

    def test_unchecked_board_is_skipped_not_failed_after_deadline(self):
        clock = D.FakeClock()
        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), http=D.FakeHttp({"api.lever.co": 500}, clock, 50.0),
                    sleep=lambda s: None, clock=clock, F={"include_titles": ["x"]})
        ctx.deadline = 40.0
        with redirect_stderr(io.StringIO()):
            got = list(D.run_pool(ctx, [("lever", "a"), ("lever", "b")], 1, "t"))
        self.assertEqual({g["status"] for g in got}, {"skipped"})

    def test_index_503_backs_off_at_least_30_seconds(self):
        waits = []
        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), http=D.FakeHttp({"collinfo": 503}), sleep=waits.append,
                    F={"include_titles": ["x"]})
        with self.assertRaises(D.HttpStatus):
            D._retry(ctx, lambda: ctx.http.get_json(D.COLLINFO), tries=2, waits=(3,))
        self.assertEqual(waits, [30])

    def test_503_wait_never_runs_past_the_budget(self):
        clock, waits = D.FakeClock(), []
        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), http=D.FakeHttp({"collinfo": 503}), sleep=waits.append,
                    clock=clock, F={"include_titles": ["x"]})
        ctx.deadline = 10.0
        with self.assertRaises(D.OutOfTime):
            D._retry(ctx, lambda: ctx.http.get_json(D.COLLINFO), tries=2, waits=(3,))
        self.assertEqual(waits, [])


class TestRefusedSettings(NoNetwork):
    def run_main(self, argv):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            code = D.main(argv)
        return code, err.getvalue()

    def test_negative_or_unusable_time_budget_is_refused(self):
        for bad in ("-3", "-0.5", "nan", "inf"):
            code, err = self.run_main(["--sweep", "--max-minutes", bad])
            self.assertEqual(code, 2, bad)
            self.assertIn("--max-minutes must be 0", err)

    def test_wrong_true_false_setting_stops_discovery_plainly(self):
        for bad in ('"maybe"', "", '"false"'):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "filters.yaml"
                path.write_text(f"include_titles: [welder]\nrequire_us: {bad}\n")
                with self.assertRaises(D.config_files.ConfigError) as caught:
                    D.load_filters(path)
            self.assertIn("require_us must be true or false", str(caught.exception))

    def test_no_pyyaml_prints_the_install_line(self):
        with mock.patch.dict(sys.modules, {"yaml": None}):
            code, err = self.run_main(["--sweep"])
        self.assertEqual(code, 2)
        self.assertIn("python3 -m pip install -r pipeline/job-crawler/requirements.txt", err)
        self.assertNotIn("Traceback", err)


class TestPlainFailures(NoNetwork):
    def test_empty_index_list_is_a_note_not_a_crash(self):
        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), http=D.FakeHttp({"collinfo": []}), sleep=lambda s: None,
                    F={"include_titles": ["welder"]})
        with redirect_stderr(io.StringIO()):
            slugs, notes, progress = D.harvest(ctx, ["lever"])
        self.assertEqual(slugs, {"lever": []})
        self.assertTrue([n for n in notes if "came back empty" in n], notes)
        self.assertEqual(progress["domains_down"], ["index.commoncrawl.org"])

    def run_main(self, argv, **load):
        err = io.StringIO()
        with mock.patch.object(D, "load_filters", **load), redirect_stderr(err), redirect_stdout(io.StringIO()):
            return D.main(argv), err.getvalue()

    def test_missing_url_file_is_a_plain_message(self):
        code, err = self.run_main(["--urls", "/no/such/file"], return_value={"include_titles": ["welder"]})
        self.assertEqual(code, 2)
        self.assertIn("Can't read the URL list /no/such/file", err)

    def test_broken_filters_is_a_plain_exit_2(self):
        code, err = self.run_main(["--queries"], side_effect=D.config_files.ConfigError("filters.yaml is missing"))
        self.assertEqual(code, 2)
        self.assertIn("filters.yaml is missing", err)

    def test_load_filters_refuses_missing_and_invalid_files(self):
        tmp = Path(tempfile.mkdtemp())
        with self.assertRaises(D.config_files.ConfigError):
            D.load_filters(tmp / "filters.yaml")
        (tmp / "filters.yaml").write_text("include_titles: [nurse\n")
        with self.assertRaises(D.config_files.ConfigError):
            D.load_filters(tmp / "filters.yaml")

    def test_broken_boards_file_is_refused_plainly(self):
        p = Path(tempfile.mkdtemp()) / "boards.yaml"
        p.write_text("boards:\n  - {company: Acme\n")
        with self.assertRaises(D.config_files.ConfigError):
            D.read_boards(p)

    def test_text_title_is_one_query_not_one_per_letter(self):
        p = Path(tempfile.mkdtemp()) / "filters.yaml"
        p.write_text("include_titles: paralegal\nhome_metros: tulsa\n")
        F = D.load_filters(p)
        self.assertEqual(F["include_titles"], ["paralegal"])
        self.assertEqual(F["home_metros"], ["tulsa"])
        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), http=D.FakeHttp({}), F=F)
        res = D.queries_mode(ctx, mock.Mock(company=None))
        self.assertIn("paralegal jobs tulsa", res["queries"])
        self.assertNotIn("p jobs tulsa", res["queries"])


class TestNewAtsAndPacing(NoNetwork):
    def test_new_ats_url_parsing_and_spoof_rejection(self):
        self.assertEqual(D.parse_board_url("https://jobs.eu.lever.co/globex/123")[:2], ("lever", "eu/globex"))
        self.assertEqual(D.parse_board_url("https://globex.bamboohr.com/careers/9")[:2], ("bamboohr", "globex"))
        self.assertEqual(D.parse_board_url("https://ats.rippling.com/globex/jobs/uuid")[:2], ("rippling", "globex"))
        self.assertEqual(D.parse_board_url("https://jobs.gem.com/globex/1")[:2], ("gem", "globex"))
        self.assertEqual(D.parse_board_url("https://globex.recruitee.com/o/nurse")[:2], ("recruitee", "globex"))
        self.assertEqual(D.parse_board_url("https://globex.breezy.hr/p/abc123")[:2], ("breezy", "globex"))
        self.assertEqual(D.parse_board_url("https://globex.pinpointhq.com/postings/uuid")[:2], ("pinpoint", "globex"))
        self.assertEqual(D.parse_board_url("https://careers.harbor.example/ca/fr/job/R12/Baker")[:2],
                         ("phenom", "careers.harbor.example|fr_ca|ca"))
        self.assertEqual(D.parse_board_url("https://jobs.polymer.co/globex/12")[:2], ("polymer", "globex"))
        self.assertEqual(D.parse_board_url("https://jobs.harbor.example/careers/job/12345?domain=harbor.example")[:2],
                         ("eightfold", "jobs.harbor.example|harbor.example"))
        self.assertEqual(D.parse_board_url("https://hh.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/9")[:2],
                         ("oracle", "hh.fa.oraclecloud.com|CX_1"))
        self.assertEqual(D.parse_board_url("https://careers.harbor.example/us/en/job/P-1")[:2],
                         ("phenom", "careers.harbor.example"))
        self.assertIsNone(D.parse_board_url("https://evilgreenhouse.io/globex/jobs/1")[0])

    def test_lever_us_to_eu_fallback_stores_eu_slug(self):
        http = D.FakeHttp({"api.lever.co/v0/postings/euroco": 404,
                           "api.eu.lever.co/v0/postings/euroco": [{"text": "Registered Nurse"}]})
        r = D.probe("lever", "euroco", http, sleep=lambda s: None)
        self.assertEqual(r["status"], "live")
        self.assertEqual(r["slug"], "eu/euroco")

    def test_search_sites_are_asked_for_every_title(self):
        F = {"include_titles": ["accountant", "registered nurse"]}
        def answer(names):
            return {"data": {"count": len(names), "positions": [{"name": n, "locations": ["Tulsa, OK"]} for n in names]}}
        http = D.FakeHttp({"query=registered": answer(["Registered Nurse"]), "query=accountant": answer([])})
        r = D.probe("eightfold", "jobs.harbor.example|harbor.example", http, F=F, sleep=lambda s: None)
        self.assertEqual((r["status"], r["titles"]), ("live", ["Registered Nurse"]))
        http = D.FakeHttp({"query=registered": answer([]), "query=accountant": answer([]), "query=&": answer(["Welder"])})
        r = D.probe("eightfold", "jobs.harbor.example|harbor.example", http, F=F, sleep=lambda s: None)
        self.assertEqual((r["status"], r["titles"]), ("live", ["Welder"]))

    def test_a_board_is_judged_by_the_same_title_rule_as_the_crawl(self):
        F = {"include_titles": ["registered nurse", "architect"], "include_title_regex": [r"^Staff Nurse\b"],
             "generic_titles": ["architect"], "generic_title_blockers": ["landscape"]}
        self.assertEqual(D.matching_titles(["Staff Nurse", "Landscape Architect", "Architect", "Cook"], F),
                         ["Staff Nurse", "Architect"])
        self.assertNotEqual(D.titles_key(F), D.titles_key(dict(F, include_title_regex=[])))

    def test_bamboohr_302_reports_dead(self):
        http = D.FakeHttp({"bamboohr.com/careers/list": 302})
        r = D.probe("bamboohr", "missingco", http, sleep=lambda s: None)
        self.assertEqual(r["status"], "dead")
        self.assertEqual(r["error"], "HTTP 302")

    def test_family_workers_caps_workable_at_2(self):
        import threading, time
        self.assertEqual(D.FAMILY_WORKERS["workable"], 2)
        lock = threading.Lock()
        active, peak = [0], [0]

        def slow_probe(ats, slug):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.05)
            with lock:
                active[0] -= 1
            return {"ats": ats, "slug": slug, "status": "empty", "count": 0, "titles": [], "jobs": [], "name": None, "error": None}

        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), sleep=lambda s: None, F={"include_titles": ["x"]})
        with redirect_stderr(io.StringIO()):
            list(D.run_pool(ctx, [("workable", f"co{i}") for i in range(6)], 6, "t", probe_fn=slow_probe))
        self.assertLessEqual(peak[0], 2)

    def test_transient_retry_pass_recovers_on_second_try(self):
        seen = {}

        def flaky_probe(ats, slug):
            seen[slug] = seen.get(slug, 0) + 1
            if seen[slug] == 1:
                return {"ats": ats, "slug": slug, "status": "error", "count": 0, "titles": [], "jobs": [], "name": None, "error": "HTTP 503"}
            return {"ats": ats, "slug": slug, "status": "live", "count": 1, "titles": ["Welder"],
                    "jobs": [{"title": "Welder", "location": "Remote", "remote": True}], "name": "Acme", "error": None}

        ctx = D.Ctx(cache=Path(tempfile.mkdtemp()), sleep=lambda s: None, F={"include_titles": ["welder"]})
        with redirect_stderr(io.StringIO()):
            got = list(D.run_pool(ctx, [("lever", "flaky")], 2, "t", probe_fn=flaky_probe))
        self.assertEqual([g["status"] for g in got], ["live"])
        self.assertEqual(seen["flaky"], 2)

    def test_unchecked_result_stays_due_next_run(self):
        tmp = Path(tempfile.mkdtemp())
        b = tmp / "boards.yaml"
        b.write_text(D.FIXTURE_BOARDS)
        routes = D._fixture_routes()
        routes["api.lever.co/v0/postings/northwind"] = [{"text": "Data Analyst"}]
        clock = D.FakeClock()
        ctx = D.Ctx(boards=b, cache=tmp / "cache", http=D.FakeHttp(routes, clock, 1.0),
                    sleep=lambda s: None, F={"include_titles": ["data analyst"]}, clock=clock)
        with mock.patch.object(D, "run_pool", return_value=iter([
            {"ats": "lever", "slug": "northwind", "status": "skipped", "count": 0, "titles": [], "jobs": [], "name": None, "error": "time budget spent"}
        ])), redirect_stderr(io.StringIO()):
            res = D.sweep(ctx, D.argparse.Namespace(limit=10, workers=1, ats="lever", dry_run=False,
                                                    refresh_index=False, crawl_id=None, company=None, max_minutes=0))
        saved = D._jload(tmp / "cache" / "sweep-checked.json", {})
        self.assertEqual(saved["boards"]["lever:northwind"]["result"], D.UNCHECKED)
        self.assertEqual(res["results"]["skipped"], 1)
        # Next run sees it as due and checks it
        with redirect_stderr(io.StringIO()):
            res2 = D.sweep(ctx, D.argparse.Namespace(limit=10, workers=1, ats="lever", dry_run=False,
                                                     refresh_index=False, crawl_id=None, company=None, max_minutes=0))
        self.assertEqual(res2["checked"], 1)
        self.assertTrue(any(r["slug"] == "northwind" for r in res2["added"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
