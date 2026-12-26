#!/usr/bin/env python3
"""
Offline unit tests for liveness.py: NO network calls. Every input is a synthetic string fed
straight to the pure classifier / resolver / writer helpers. The network-touching layers
(check_ats, http_probe, _fetch_ats_ids) are intentionally NOT exercised here; they are verified
separately against the live boards.

Run:  python3 test_liveness.py           (or: python3 -m unittest test_liveness -v)
"""
import argparse
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import liveness as L

# A realistic single-line tracker row (single-quotes only inside values, like the real file).
SAMPLE_ROW = (
    '  {co:"Northwind", role:"Senior Staff Accountant", loc:"Columbus, OH, US", comp:"\u2014", compK:null, '
    'status:"lead", fit:"watch", spon:"ask", posted:"2031-02-11", source:"crawl-jobs", '
    'jd:"https://job-boards.greenhouse.io/northwind/jobs/1000000002", '
    'apply:"https://job-boards.greenhouse.io/northwind/jobs/1000000002", folder:null, refs:0, '
    'next:"Read the full JD, tailor, apply.", '
    'link:"https://job-boards.greenhouse.io/northwind/jobs/1000000002", '
    'notes:"Found by the crawler. Fresh ATS pull."},')

LIVE_JD_BODY = (
    "<html><body><h1>Registered Nurse, Medical-Surgical</h1>"
    "<h2>About the role</h2><p>You will provide direct patient care on a busy 32-bed unit, "
    "working closely with physicians, therapists and pharmacists to plan and deliver safe care.</p>"
    "<h2>Responsibilities</h2><ul><li>Assess, monitor and document patient condition</li>"
    "<li>Coordinate care plans and patient education</li></ul>"
    "<h2>Qualifications</h2><ul><li>2+ years of acute care nursing experience</li>"
    "<li>Active RN license in the state of practice</li></ul>"
    "<h2>Benefits</h2><p>Health, dental, tuition support.</p>"
    "<a href='/apply'>Apply for this job</a></body></html>")

MINI_TRACKER = (
    "<script>\n"
    'const UPDATED = "2031-03-18";\n'
    "\n"
    "const APPLICATIONS = [\n"
    '  {co:"Alpha", role:"Warehouse Supervisor", loc:"Reno, NV", status:"lead", jd:"https://jobs.ashbyhq.com/alpha/1", '
    'apply:"https://jobs.ashbyhq.com/alpha/1", link:"https://jobs.ashbyhq.com/alpha/1", notes:"x"},\n'
    '  {co:"Beta", role:"Math Teacher", loc:"NY", status:"applied", jd:null, apply:null, '
    'link:"https://x.com/b", notes:"y"},\n'
    '  {co:"Delta", role:"Sales Associate", loc:"\u2014", status:"lead", jd:null, apply:null, notes:"z"}\n'
    "];\n"
    "\n"
    "const NETWORK = [\n"
    '  {name:"Zed", status:"lead", notes:"n"}\n'
    "];\n"
    "</script>\n")


class TestCheckedDate(unittest.TestCase):
    def test_uses_the_shared_clock(self):
        fixed = datetime(2031, 3, 4, 5, 6, tzinfo=timezone(timedelta(hours=14)))
        with mock.patch.object(L.config_files, "local_now", return_value=fixed):
            self.assertEqual(L._today(argparse.Namespace(today=None)), "2031-03-04")

    def test_override_still_wins(self):
        self.assertEqual(L._today(argparse.Namespace(today="2030-01-02")), "2030-01-02")


class TestClassify(unittest.TestCase):
    def c(self, status, body, *, final=None, original="https://acme.com/jobs/12345"):
        return L.classify(status, final or original, body, original_url=original)

    def test_404_is_dead(self):
        v, r = self.c(404, "<h1>Not Found</h1>")
        self.assertEqual(v, "dead")
        self.assertIn("404", r)

    def test_410_is_dead(self):
        v, _ = self.c(410, "gone")
        self.assertEqual(v, "dead")

    def test_strong_signal_is_dead(self):
        v, r = self.c(200, "<p>This role has been filled. We are no longer accepting applications.</p>")
        self.assertEqual(v, "dead")
        self.assertIn("closed-signal", r)

    def test_position_filled_is_dead(self):
        v, _ = self.c(200, "<div>This position has been filled. Thank you for your interest.</div>")
        self.assertEqual(v, "dead")

    def test_live_jd_is_live(self):
        v, _ = self.c(200, LIVE_JD_BODY)
        self.assertEqual(v, "live")

    def test_live_jd_with_none_status_is_live(self):
        # status unknown (e.g. only a body captured) still resolves off positive JD evidence
        v, _ = self.c(None, LIVE_JD_BODY)
        self.assertEqual(v, "live")

    def test_redirect_to_careers_index_is_dead(self):
        v, r = L.classify(200, "https://acme.com/careers",
                          "<html><body>Explore roles at Acme</body></html>",
                          original_url="https://acme.com/careers/senior-accountant-req")
        self.assertEqual(v, "dead")
        self.assertIn("careers index", r)

    def test_redirect_to_site_root_is_dead(self):
        v, _ = L.classify(200, "https://acme.com/", "<html><body>Welcome</body></html>",
                          original_url="https://acme.com/jobs/98765")
        self.assertEqual(v, "dead")

    def test_ambiguous_thin_page_is_uncertain(self):
        v, _ = self.c(200, "<html><body>Loading...</body></html>")
        self.assertEqual(v, "uncertain")

    def test_ambiguous_long_page_no_apply_is_uncertain(self):
        body = "<p>" + ("some company marketing copy about our mission. " * 30) + "</p>"
        v, _ = self.c(200, body)
        self.assertEqual(v, "uncertain")

    def test_single_weak_signal_is_uncertain(self):
        # one generic word alone must NOT be enough to call a lead dead (conservative)
        v, r = self.c(200, "<p>That feature is no longer available in this region.</p>")
        self.assertEqual(v, "uncertain")
        self.assertIn("weak signal", r)

    def test_two_weak_signals_are_dead(self):
        v, r = self.c(200, "<p>This opening is no longer available; the listing has been closed.</p>")
        self.assertEqual(v, "dead")
        self.assertIn("closed-signals", r)

    def test_403_is_uncertain_not_dead(self):
        v, r = self.c(403, "")
        self.assertEqual(v, "uncertain")
        self.assertIn("403", r)

    def test_500_is_uncertain_not_dead(self):
        v, _ = self.c(503, "<h1>Service Unavailable</h1>")
        self.assertEqual(v, "uncertain")

    def test_a_live_jd_that_also_redirected_elsewhere_still_dead(self):
        # a real redirect to an index beats body content (posting was pulled)
        v, _ = L.classify(200, "https://acme.com/jobs", LIVE_JD_BODY,
                          original_url="https://acme.com/jobs/55555")
        self.assertEqual(v, "dead")


class TestResolution(unittest.TestCase):
    def test_detect_ats(self):
        self.assertEqual(L.detect_ats("https://boards.greenhouse.io/globex/jobs/1"), "greenhouse")
        self.assertEqual(L.detect_ats("https://jobs.ashbyhq.com/initech/uuid"), "ashby")
        self.assertEqual(L.detect_ats("https://jobs.lever.co/foo/uuid"), "lever")
        self.assertEqual(L.detect_ats("https://acme.example.com/jobs/search?gh_jid=1234567"), "greenhouse")
        self.assertIsNone(L.detect_ats("https://careers.example.com/founding-engineer"))

    def test_job_id_from_url(self):
        self.assertEqual(
            L.job_id_from_url("https://job-boards.greenhouse.io/northwind/jobs/1000000001", "greenhouse"),
            "1000000001")
        self.assertEqual(
            L.job_id_from_url("https://acme.example.com/jobs/search?gh_jid=1234567", "greenhouse"), "1234567")
        self.assertEqual(
            L.job_id_from_url("https://jobs.ashbyhq.com/northwind/0A0B0C0D-1111-4222-8333-444455556666",
                              "ashby"),
            "0a0b0c0d-1111-4222-8333-444455556666")

    def test_slug_from_url(self):
        self.assertEqual(
            L.slug_from_url("https://job-boards.greenhouse.io/northwind/jobs/1", "greenhouse"), "northwind")
        self.assertEqual(
            L.slug_from_url("https://jobs.ashbyhq.com/northwind/uuid", "ashby"), "northwind")
        self.assertEqual(L.slug_from_url("https://jobs.lever.co/foo/uuid", "lever"), "foo")
        self.assertIsNone(L.slug_from_url("https://acme.example.com/jobs/search?gh_jid=1234567", "greenhouse"))

    def test_resolve_target_slug_in_path(self):
        self.assertEqual(
            L.resolve_target("https://job-boards.greenhouse.io/northwind/jobs/1000000001"),
            ("greenhouse", "northwind", "1000000001"))

    def test_resolve_target_company_hosted_needs_boards_map(self):
        url = "https://acme.example.com/jobs/search?gh_jid=1234567"
        # without a boards map, the slug is unknowable -> None -> HTTP fallback
        self.assertIsNone(L.resolve_target(url))
        # with the company + boards map, it resolves to the acme board
        bmap = {"acme": ("greenhouse", "acme")}
        self.assertEqual(L.resolve_target(url, company="Acme", boards_map=bmap),
                         ("greenhouse", "acme", "1234567"))

    def test_board_lookup_ignores_noise_company(self):
        bmap = {"acme": ("greenhouse", "acme"), "initech": ("ashby", "initech")}
        self.assertEqual(L._board_lookup("Acme", bmap), ("greenhouse", "acme"))
        self.assertIsNone(L._board_lookup("Hooli (via Umbrella Staffing)", bmap))

    def test_has_job_id_and_index(self):
        self.assertTrue(L._has_job_id("https://x.com/jobs/12345"))
        self.assertTrue(L._has_job_id("https://jobs.ashbyhq.com/a/0a0b0c0d-1111-4222-8333-444455556666"))
        self.assertFalse(L._has_job_id("https://x.com/careers"))
        self.assertTrue(L._looks_like_index("https://x.com/careers"))
        self.assertTrue(L._looks_like_index("https://x.com/"))
        self.assertFalse(L._looks_like_index("https://x.com/careers/senior-accountant-req"))

    def test_check_url_linkedin_is_uncertain_no_network(self):
        v, r = L.check_url("https://www.linkedin.com/jobs/view/1234567890/")
        self.assertEqual(v, "uncertain")
        self.assertIn("auth-walled", r)

    def test_check_url_empty_is_uncertain(self):
        v, _ = L.check_url(None)
        self.assertEqual(v, "uncertain")


class TestTrackerWriter(unittest.TestCase):
    def test_set_liveness_basic_and_idempotent(self):
        out = L.set_liveness_on_line(SAMPLE_ROW, "dead", "2031-03-18")
        self.assertIsNotNone(out)
        self.assertEqual(out.count('liveness:"'), 1)
        self.assertEqual(out.count('checked:"'), 1)
        self.assertIn('liveness:"dead"', out)
        self.assertIn('checked:"2031-03-18"', out)
        self.assertTrue(out.rstrip().endswith("},"))
        self.assertEqual(L._field(out, "co"), "Northwind")           # untouched
        self.assertEqual(L._field(out, "status"), "lead")          # untouched
        # re-stamp: still exactly one field each, value updated (no duplication)
        again = L.set_liveness_on_line(out, "live", "2031-03-19")
        self.assertEqual(again.count('liveness:"'), 1)
        self.assertIn('liveness:"live"', again)
        self.assertIn('checked:"2031-03-19"', again)
        # same inputs -> identical output (true idempotency)
        self.assertEqual(L.set_liveness_on_line(out, "dead", "2031-03-18"), out)

    def test_set_liveness_rejects_non_row(self):
        self.assertIsNone(L.set_liveness_on_line("not a row object", "dead", "2031-03-18"))

    def test_parse_applications(self):
        rows = L.parse_applications(MINI_TRACKER)
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["co"] for r in rows], ["Alpha", "Beta", "Delta"])
        self.assertEqual(rows[0]["url"], "https://jobs.ashbyhq.com/alpha/1")
        self.assertEqual(rows[1]["url"], "https://x.com/b")          # apply/jd null -> link
        self.assertIsNone(rows[2]["url"])                            # no apply/jd/link at all

    def test_rewrite_tracker_is_safe_and_validated(self):
        rows = L.parse_applications(MINI_TRACKER)
        updates = {r["idx"]: v for r, v in zip(rows, ["dead", "uncertain", "live"])}
        new_text, note = L.rewrite_tracker(MINI_TRACKER, updates, "2031-03-18")
        self.assertTrue(note.startswith("ok"), note)
        # structure preserved
        self.assertEqual(new_text.count('co:"'), MINI_TRACKER.count('co:"'))
        self.assertEqual(new_text.count("const NETWORK = ["), 1)
        self.assertEqual(len(new_text.split("\n")), len(MINI_TRACKER.split("\n")))
        # every checked row now annotated exactly once
        self.assertEqual(new_text.count('liveness:"'), 3)
        self.assertEqual(new_text.count('checked:"2031-03-18"'), 3)
        # and it still parses back to the same rows
        self.assertEqual(len(L.parse_applications(new_text)), 3)
        # the network row (NETWORK array) was NOT annotated
        self.assertNotIn('name:"Zed", status:"lead", notes:"n", liveness', new_text)

    def test_a_row_the_crawler_writes_over_several_lines(self):
        import crawl
        lead = dict(company="Harbor", title="Cook {nights}", location="Troy, OH", url="https://jobs.lever.co/harbor/1",
                    posted_at="2031-03-01", ats="lever", source="ats", remote=False)
        text = MINI_TRACKER.replace(L._APP_START + "\n", L._APP_START + "\n" + crawl._js_row(lead).rstrip("\n") + "\n", 1)
        rows = L.parse_applications(text)
        self.assertEqual((len(rows), rows[0]["url"], rows[0]["status"]), (4, "https://jobs.lever.co/harbor/1", "lead"))
        new, note = L.rewrite_tracker(text, {r["idx"]: "dead" for r in rows}, "2031-03-18")
        self.assertTrue(note.startswith("ok: 4"), note)
        self.assertEqual(new.count('liveness:"dead", checked:"2031-03-18"'), 4)
        again = L.rewrite_tracker(new, {r["idx"]: "dead" for r in L.parse_applications(new)}, "2031-03-18")
        self.assertTrue(again[1].startswith("already current"), again[1])
        split = new.replace(', liveness:"dead", checked:', ',\n   liveness:"dead",\n   checked:', 1)  # a person put the stamp on its own lines
        moved, note = L.rewrite_tracker(split, {r["idx"]: "live" for r in L.parse_applications(split)[:1]}, "2031-04-01")
        self.assertTrue(note.startswith("ok: 1"), note)
        self.assertEqual(L.parse_applications(moved)[1:][0]["line"], L.parse_applications(split)[1:][0]["line"])
        own = '  {co:"Alpha",\n   apply:"https://x.example/1"\n  },'  # a closing brace on its own line keeps its line
        self.assertEqual(L.set_liveness_on_line(own, "live", "2031-03-18").count("\n"), 2)

    def test_rewrite_tracker_idempotent(self):
        rows = L.parse_applications(MINI_TRACKER)
        updates = {r["idx"]: "dead" for r in rows}
        once, _ = L.rewrite_tracker(MINI_TRACKER, updates, "2031-03-18")
        rows2 = L.parse_applications(once)
        updates2 = {r["idx"]: "dead" for r in rows2}
        twice, note = L.rewrite_tracker(once, updates2, "2031-03-18")
        self.assertEqual(once, twice)                               # no drift on re-run
        self.assertTrue(note.startswith("already current"), note)


class TestNewBoards(unittest.TestCase):
    UID = "0b1c2d3e-0000-4000-8000-00000000000b"

    def test_detect_and_resolve_new_ats(self):
        cases = [
            (f"https://jobs.eu.lever.co/acme/{self.UID}", "lever_eu", "acme", self.UID),
            ("https://jobs.gem.com/acme/nurse-lead", "gem", "acme", "nurse-lead"),
            ("https://acme.recruitee.com/o/accountant-2", "recruitee", "acme", "accountant-2"),
            ("https://acme.breezy.hr/p/0b1c2d3e0000-welder", "breezy", "acme", "0b1c2d3e0000"),
            (f"https://acme.pinpointhq.com/en/postings/{self.UID}", "pinpoint", "acme", self.UID),
            ("https://jobs.polymer.co/acme/445566", "polymer", "acme", "445566"),
        ]
        for url, ats, slug, jid in cases:
            self.assertEqual(L.resolve_target(url), (ats, slug, jid), url)

    def test_a_lever_error_body_is_never_a_dead_job(self):
        with mock.patch.object(L, "fetch", lambda url, timeout=25: {"error": "rate limited"}):
            self.assertEqual(L.check_url(f"https://jobs.lever.co/acme/{self.UID}")[0], "uncertain")

    def test_spoofed_domains_rejected(self):
        for bad in ("https://evil-lever.co/acme/1", "https://evilgreenhouse.io/acme/jobs/1",
                    "https://not-ashbyhq.com/acme/1"):
            self.assertIsNone(L.detect_ats(bad), bad)

    def test_lever_eu_queries_eu_api_not_us(self):
        called = []

        def stub_fetch(url, timeout=25):
            called.append(url)
            return [{"id": self.UID}]

        with mock.patch.object(L, "fetch", stub_fetch):
            v, r = L.check_url(f"https://jobs.eu.lever.co/acme/{self.UID}")
        self.assertEqual(v, "live")
        self.assertIn("Lever EU", r)
        self.assertEqual(len(called), 1)
        self.assertIn("api.eu.lever.co", called[0])
        self.assertNotIn("api.lever.co", called[0])

    def test_six_new_ats_api_checks(self):
        payloads = {
            "gem": [{"id": "nurse-lead"}],
            "recruitee": {"offers": [{"slug": "accountant-2"}]},
            "breezy": [{"id": "0b1c2d3e0000"}],
            "pinpoint": {"data": [{"path": f"/en/postings/{self.UID}"}]},
            "polymer": {"items": [{"id": "445566"}]},
        }
        urls = {
            "gem": "https://jobs.gem.com/globex/nurse-lead",
            "recruitee": "https://globex.recruitee.com/o/accountant-2",
            "breezy": "https://globex.breezy.hr/p/0b1c2d3e0000-welder",
            "pinpoint": f"https://globex.pinpointhq.com/en/postings/{self.UID}",
            "polymer": "https://jobs.polymer.co/globex/445566",
        }
        for ats, data in payloads.items():
            with mock.patch.object(L, "fetch", return_value=data):
                v, _ = L.check_url(urls[ats])
                self.assertEqual(v, "live", ats)
            with mock.patch.object(L, "fetch", return_value=[] if isinstance(data, list) else {"offers": [], "data": [], "items": []}):
                v, _ = L.check_url(urls[ats])
                self.assertEqual(v, "dead", ats)


    def test_polymer_reads_every_page_and_its_own_job_id(self):
        pages = {1: {"items": [{"job_id": 101}], "meta": {"is_last": False, "count": 2}},
                 2: {"items": [{"job_id": 102}], "meta": {"is_last": True, "count": 2}}}
        def paged(url, **k):
            return pages[2 if "page=2" in url else 1]
        with mock.patch.object(L, "fetch", side_effect=paged):
            self.assertEqual(L.check_url("https://jobs.polymer.co/globex/102")[0], "live")
            self.assertEqual(L.check_url("https://jobs.polymer.co/globex/999")[0], "dead")
        short = {"items": [{"job_id": 101}], "meta": {"is_last": True, "count": 40}}
        with mock.patch.object(L, "fetch", return_value=short):
            self.assertEqual(L.check_url("https://jobs.polymer.co/globex/999")[0], "uncertain")


class TestEightfold(unittest.TestCase):
    def test_html_never_returns_live_for_eightfold(self):
        v, r = L.classify(200, "https://jobs.harbor.example/careers/job/12345678?domain=harbor.example",
                          LIVE_JD_BODY,
                          original_url="https://jobs.harbor.example/careers/job/12345678?domain=harbor.example")
        self.assertEqual(v, "uncertain")
        self.assertIn("client-side", r)
        v2, _ = L.classify(200, "https://careers.harbor.example/job/1",
                           LIVE_JD_BODY + '<script src="https://static.eightfold.ai/app.js"></script>',
                           original_url="https://careers.harbor.example/job/1")
        self.assertEqual(v2, "uncertain")

    def test_classify_eightfold_live_dead_uncertain(self):
        v, r = L.classify_eightfold(200, '{"data": {"id": 9001001, "displayJobId": "R-9001"}}', "9001001", "harbor.example")
        self.assertEqual(v, "live")
        self.assertIn("R-9001", r)
        v, _ = L.classify_eightfold(404, '{"error": {"message": "Position not found"}}', "9001001", "harbor.example")
        self.assertEqual(v, "dead")
        v, _ = L.classify_eightfold(500, "error", "9001001", "harbor.example")
        self.assertEqual(v, "uncertain")

    def test_missing_pid_or_domain_is_uncertain_without_network(self):
        with mock.patch.object(L.http_util, "read_url", side_effect=AssertionError("network used")):
            v, r = L.check_eightfold("https://jobs.harbor.example/careers/job/9001001")
        self.assertEqual(v, "uncertain")
        self.assertIn("no position id or domain", r)


if __name__ == "__main__":
    unittest.main(verbosity=2)
