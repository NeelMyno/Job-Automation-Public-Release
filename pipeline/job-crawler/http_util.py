#!/usr/bin/env python3
"""
One shared way for the crawler to read a URL: asks for gzip (smaller transfers, kinder to the
server) and retries a read that was cut off or timed out, which some networks and proxies do to
large responses. An HTTP error status (404, 429, 500...) is NOT retried here; it is raised as
urllib.error.HTTPError so each caller decides what it means.

If every try is cut off and `curl` is installed, the same GET is made once with curl. Some proxies
(common on work and school networks) truncate large responses to Python's built-in client while
curl reads them in full; without this, those boards would show up as errors on such a network.
Request headers go to curl on its standard input, never on its command line, so a key in a header
(USAJOBS sends one) is not visible to other programs in the process list.

A caller with a time budget passes `deadline` (a time.monotonic() value). Every try, every pause
and the curl retry then get at most the time left, and once it is spent the read stops with
OutOfTime instead of starting another try.

Stdlib only (curl is optional). Used by crawl.py, hn.py, sources.py and discover.py.
"""
import gzip, http.client, http.cookiejar, io, shutil, socket, subprocess, time, urllib.error, urllib.parse, urllib.request
from email.message import Message

# The User-Agent every part of the crawler sends: says what it is and where it lives.
UA = "job-crawler/1.0 (open-source personal job search; polite, low volume)"

TRANSIENT = (http.client.IncompleteRead, http.client.RemoteDisconnected, ConnectionError,
             socket.timeout, TimeoutError)
MIN_TRY_SECONDS = 1.0  # a try with less time than this left is not started

# Rate-limit retry settings (opt-in via retry_429=True). A Retry-After longer than
# MAX_RETRY_AFTER_S re-raises immediately so a long ban never hangs the run.
RATE_LIMIT_ATTEMPTS = 6
RATE_LIMIT_PAUSES_S = (5, 10, 20, 40, 60)
MAX_RETRY_AFTER_S = 90
# Workday's 429 is a bot check on the client address, handled by the shared host pacer in crawl.py.
NO_WAIT_429_HOSTS = (".myworkdayjobs.com",)

# One cookie jar for every Workday request of the run, scoped per host by CookieJar's normal rules.
_workday_cookies = http.cookiejar.CookieJar()
_workday_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_workday_cookies))


def reset_cookies():
    """Empty the Workday cookie jar (a new crawl, or a test)."""
    _workday_cookies.clear()


def _no_wait_429(url):
    if not isinstance(url, str):
        return False
    return (urllib.parse.urlsplit(url).hostname or "").lower().endswith(NO_WAIT_429_HOSTS)


def _rate_limit_pause(exc, attempt):
    """Seconds to wait after a 429: numeric Retry-After if present, else the backoff schedule.
    A Retry-After above MAX_RETRY_AFTER_S re-raises the HTTPError at once."""
    ra = (exc.headers or {}).get("Retry-After") if getattr(exc, "headers", None) is not None else None
    if ra and str(ra).strip().isdigit():
        if int(ra) > MAX_RETRY_AFTER_S:
            raise exc
        return int(ra)
    return RATE_LIMIT_PAUSES_S[min(attempt, len(RATE_LIMIT_PAUSES_S) - 1)]


class OutOfTime(TimeoutError):
    """The caller's time budget ran out before the read could finish."""


def _q(v):
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _curl_get(req, timeout):
    """GET `req` with curl. Returns the text, raises HTTPError on a 4xx/5xx, None if curl failed.
    The headers and URL are passed as a curl config on stdin (`-K -`), not as arguments."""
    curl = shutil.which("curl")
    if not curl or req.data is not None or timeout < MIN_TRY_SECONDS:
        return None
    cfg = [f"url = {_q(req.full_url)}"]
    for k, v in req.header_items():
        if k.lower() != "accept-encoding":
            cfg.append(f"header = {_q(f'{k}: {v}')}")
    cmd = [curl, "-sS", "-L", "--compressed", "--max-time", str(max(1, int(timeout))),
           "-w", "\n%{http_code}", "-K", "-"]
    try:
        out = subprocess.run(cmd, input=("\n".join(cfg) + "\n").encode("utf-8"), capture_output=True,
                             timeout=int(timeout) + 3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    body, _, code = out.stdout.rpartition(b"\n")
    try:
        status = int(code)
    except ValueError:
        return None
    if status >= 400:
        raise urllib.error.HTTPError(req.full_url, status, "HTTP error (via curl)", Message(),
                                     io.BytesIO(body))
    return body.decode("utf-8", "replace")


def read_url(req, timeout=25, tries=3, pause=1.5, deadline=None, clock=time.monotonic,
             sleep=time.sleep, opener=None, curl=None, retry_429=False, retry_5xx=False):
    """Read `req` (a urllib.request.Request) and return the decoded text. With `deadline` (a
    clock() value), no try, pause or curl retry runs past it; OutOfTime is raised once it is spent.
    With retry_429=True, HTTP 429 is retried using Retry-After or backoff (except hosts in
    NO_WAIT_429_HOSTS or Retry-After > MAX_RETRY_AFTER_S, which re-raise immediately). With
    retry_5xx=True, HTTP 5xx is retried within `tries`.
    `opener`, `curl`, `clock` and `sleep` exist so the tests can run with no network."""
    if opener is None:
        opener = _workday_opener.open if _no_wait_429(req.full_url) else urllib.request.urlopen
    curl = curl or _curl_get

    def left():
        return None if deadline is None else deadline - clock()

    def budget(t):
        lt = left()
        return t if lt is None else min(t, lt)

    if not req.has_header("Accept-encoding"):
        req.add_header("Accept-Encoding", "gzip")
    last = None
    k = 0
    rl_attempts = 0
    while True:
        t = budget(timeout)
        if t < MIN_TRY_SECONDS:
            raise OutOfTime(f"time budget spent before {req.full_url} could be read") from last
        try:
            with opener(req, timeout=t) as r:
                body = r.read()
                if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                    body = gzip.decompress(body)
                return body.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 429 and retry_429 and not _no_wait_429(req.full_url):
                if rl_attempts + 1 < RATE_LIMIT_ATTEMPTS:
                    wait = _rate_limit_pause(e, rl_attempts)
                    lt = left()
                    if lt is not None and wait >= lt:
                        raise OutOfTime(f"time budget spent waiting out HTTP 429 on {req.full_url}") from e
                    sleep(wait)
                    rl_attempts += 1
                    continue
                raise
            if e.code >= 500 and retry_5xx and k + 1 < tries:
                last = e
                p = budget(pause * (k + 1))
                if p <= 0:
                    raise OutOfTime(f"time budget spent before retrying {req.full_url}") from e
                sleep(p)
                k += 1
                continue
            raise
        except urllib.error.URLError as e:
            if not isinstance(e.reason, TRANSIENT):
                raise
            last = e
        except TRANSIENT as e:
            last = e
        if k >= tries - 1:
            break
        p = budget(pause * (k + 1))
        if p > 0:
            sleep(p)
        k += 1
    if isinstance(last, urllib.error.HTTPError):
        raise last
    # No deadline: curl gets twice the timeout (it is the slow-proxy fallback). With one: the
    # same timeout, capped by the time left.
    t = timeout * 2 if deadline is None else budget(timeout)
    text = curl(req, t) if t >= MIN_TRY_SECONDS else None
    if text is not None:
        return text
    if deadline is not None and left() < MIN_TRY_SECONDS:
        raise OutOfTime(f"time budget spent before {req.full_url} could be read") from last
    raise last
