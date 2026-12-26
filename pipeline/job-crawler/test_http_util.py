#!/usr/bin/env python3
"""
Offline tests for http_util.py: NO network. A fake clock, a fake opener and a fake curl stand in
for the real ones, so the time budget and the curl fallback can be checked exactly.

Run:  python3 test_http_util.py
"""
import socket, subprocess, unittest, urllib.request
from unittest import mock

import http_util as H


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def slow_opener(clock, timeouts):
    """Every call 'waits' its full timeout, then times out."""
    def opener(req, timeout):
        timeouts.append(timeout)
        clock.t += timeout
        raise socket.timeout("timed out")
    return opener


def req():
    return urllib.request.Request("https://example.test/jobs", headers={"User-Agent": H.UA})


class TestDeadline(unittest.TestCase):
    def test_no_deadline_keeps_old_behaviour(self):
        clock, timeouts, curl_t = FakeClock(), [], []
        with self.assertRaises(socket.timeout):
            H.read_url(req(), timeout=25, clock=clock, sleep=clock.sleep,
                       opener=slow_opener(clock, timeouts), curl=lambda r, t: curl_t.append(t))
        self.assertEqual(timeouts, [25, 25, 25])
        self.assertEqual(curl_t, [50])

    def test_every_try_and_curl_capped_by_time_left(self):
        clock, timeouts, curl_t = FakeClock(), [], []
        with self.assertRaises(H.OutOfTime):
            H.read_url(req(), timeout=25, deadline=40, clock=clock, sleep=clock.sleep,
                       opener=slow_opener(clock, timeouts), curl=lambda r, t: curl_t.append(t))
        self.assertLessEqual(clock.t, 40)
        self.assertEqual(timeouts[0], 25)
        self.assertTrue(all(t <= 40 for t in timeouts))
        self.assertFalse(curl_t, "no time left, so curl must not start")

    def test_curl_gets_only_the_time_left(self):
        clock, curl_t = FakeClock(), []
        H.read_url(req(), timeout=25, tries=1, deadline=30, clock=clock, sleep=clock.sleep,
                   opener=slow_opener(clock, []), curl=lambda r, t: curl_t.append(t) or "ok")
        self.assertEqual(curl_t, [5])

    def test_spent_deadline_starts_nothing(self):
        clock, timeouts = FakeClock(), []
        clock.t = 100
        with self.assertRaises(H.OutOfTime):
            H.read_url(req(), deadline=99, clock=clock, opener=slow_opener(clock, timeouts))
        self.assertEqual(timeouts, [])


class TestCurlHeaders(unittest.TestCase):
    def test_headers_go_on_stdin_not_argv(self):
        r = urllib.request.Request("https://data.usajobs.gov/api/Search?Keyword=nurse",
                                   headers={"Authorization-Key": "secret-key-123", "User-Agent": "x@y.z"})
        seen = {}

        def fake_run(cmd, input=None, capture_output=None, timeout=None):
            seen["cmd"], seen["input"] = cmd, input
            return subprocess.CompletedProcess(cmd, 0, stdout=b'{"ok": 1}\n200', stderr=b"")
        with mock.patch.object(H.shutil, "which", return_value="/usr/bin/curl"), \
                mock.patch.object(H.subprocess, "run", fake_run):
            self.assertEqual(H._curl_get(r, 20), '{"ok": 1}')
        self.assertFalse([a for a in seen["cmd"] if "secret-key-123" in a or "usajobs" in a])
        self.assertIn(b'header = "Authorization-key: secret-key-123"', seen["input"])
        self.assertIn("-K", seen["cmd"])


class TestUserAgent(unittest.TestCase):
    def test_honest_identifying_agent(self):
        self.assertTrue(H.UA.startswith("job-crawler/"))
        self.assertNotIn("Mozilla", H.UA)


class _OkResp:
    def __init__(self, body=b'{"ok": 1}', headers=None):
        self._body = body
        self.headers = headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


class TestRateLimitAndCookies(unittest.TestCase):
    def _err_429(self, url, retry_after=None):
        import io, urllib.error
        from email.message import Message
        hdrs = Message()
        if retry_after is not None:
            hdrs["Retry-After"] = str(retry_after)
        return urllib.error.HTTPError(url, 429, "Too Many Requests", hdrs, io.BytesIO(b""))

    def test_retry_after_5_waits_and_retries(self):
        clock = FakeClock()
        calls = [0]

        def opener(r, timeout):
            calls[0] += 1
            if calls[0] == 1:
                raise self._err_429(r.full_url, 5)
            return _OkResp(b'{"jobs": []}')

        body = H.read_url(req(), clock=clock, sleep=clock.sleep, opener=opener, retry_429=True)
        self.assertEqual(body, '{"jobs": []}')
        self.assertEqual(calls[0], 2)
        self.assertEqual(clock.t, 5.0)

    def test_retry_after_long_reraises_with_zero_sleep(self):
        import urllib.error
        clock = FakeClock()
        sleeps = []

        def opener(r, timeout):
            raise self._err_429(r.full_url, 73770)

        with self.assertRaises(urllib.error.HTTPError) as caught:
            H.read_url(req(), clock=clock, sleep=sleeps.append, opener=opener, retry_429=True)
        self.assertEqual(caught.exception.code, 429)
        self.assertEqual(sleeps, [])

    def test_workday_429_reraises_immediately(self):
        import urllib.error
        sleeps = []
        wd = urllib.request.Request("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Ext/jobs",
                                    headers={"User-Agent": H.UA})

        def opener(r, timeout):
            raise self._err_429(r.full_url, 5)

        with self.assertRaises(urllib.error.HTTPError) as caught:
            H.read_url(wd, sleep=sleeps.append, opener=opener, retry_429=True)
        self.assertEqual(caught.exception.code, 429)
        self.assertEqual(sleeps, [])

    def test_reset_cookies_clears_workday_jar(self):
        import http.cookiejar
        ck = http.cookiejar.Cookie(
            version=0, name="wd_test", value="1", port=None, port_specified=False,
            domain="acme.wd5.myworkdayjobs.com", domain_specified=True, domain_initial_dot=False,
            path="/", path_specified=True, secure=True, expires=None, discard=True,
            comment=None, comment_url=None, rest={}, rfc2109=False)
        H._workday_cookies.set_cookie(ck)
        self.assertEqual(len(H._workday_cookies), 1)
        H.reset_cookies()
        self.assertEqual(len(H._workday_cookies), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
