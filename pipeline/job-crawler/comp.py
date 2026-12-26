#!/usr/bin/env python3
"""A role's pay ("comp"): the board's own pay fields first, else the pay line in its description.

Pure functions, no network, stdlib only. `parse(structured, text)` returns
  comp_text     short, human ("$100K-$120K/yr", or the board's own summary), at most 120 characters
  comp_min_usd  lowest annual USD salary the posting states, an integer, or None
  comp_max_usd  highest annual USD salary the posting states, an integer, or None
  comp_source   'structured' (the board's pay fields) | 'text' (the description) | None

HONESTY: every figure is copied from the posting. Nothing is estimated, converted or rounded into
a new number: an hourly, monthly or non-USD figure keeps its text and leaves min/max empty; equity,
bonuses, stipends, funding rounds, revenue and "401k" are never pay; a posting that states no pay
gives four Nones.

Structured readers (`*_pay`) turn one ATS's pay fields into {"ranges": [...], "summary": str|None},
each range {"min", "max", "currency", "interval"} with interval one of year/month/week/day/hour/None.

Run:  python3 comp.py --selftest
"""
import re
import sys
from decimal import Decimal

MAX_TEXT = 120
# An annual salary below or above these is not a salary (a benefit like "$10,000 per year"
# coverage, or revenue like "$100,000,000"); such a figure is ignored, never stored as pay.
ANNUAL_FLOOR = 20_000
ANNUAL_CEIL = 1_500_000
# A geo-tier list is one block of text; a pay figure further than this from the first pay figure is
# a different statement (an "average total compensation" line elsewhere), not another tier.
TIER_SPAN = 400
# A figure this close after a kept pay figure continues the same pay list (a regional tier).
LIST_GAP = 60

NONE = dict(comp_text=None, comp_min_usd=None, comp_max_usd=None, comp_source=None)


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _interval(s):
    """Map an ATS's interval word ('1 YEAR', 'per-hour-wage', 'annual', 'hourly' ...) to ours."""
    t = (s or "").lower()
    for word, iv in (("hour", "hour"), ("month", "month"), ("week", "week"), ("day", "day"),
                     ("daily", "day"), ("year", "year"), ("annual", "year"), ("annum", "year")):
        if word in t:
            return iv
    return None


def _range(lo, hi, cur, interval, region=None):
    lo, hi = _num(lo), _num(hi)
    if lo is None and hi is None:
        return None
    return dict(min=lo if lo is not None else hi, max=hi if hi is not None else lo,
                one_end="from" if hi is None else "up to" if lo is None else None,
                currency=(cur or "").strip().upper() or None, interval=interval,
                region=region.strip() if isinstance(region, str) and region.strip() else None)


# A bullet that starts a new item: whitespace, a bullet mark, a space, then a word (not a figure),
# so "$90.5K - $120K" is one range while "$90K - We offer ..." ends at the bullet.
_BULLET = re.compile(r"\s[-\u2013\u2014\u2022*\u00b7]\s+(?=[A-Za-z])")


def _clip(s):
    """At most MAX_TEXT characters, cut at a line or bullet boundary, never inside a word."""
    lines = [ln for ln in (s or "").splitlines() if ln.strip()]
    keep = []
    for ln in lines:  # up to and including the first line that holds a figure
        keep.append(ln)
        if re.search(r"\d", ln):
            break
    s = re.sub(r"\s+", " ", " ".join(keep)).strip()
    b = _BULLET.search(s)
    if b and re.search(r"\d", s[:b.start()]):
        s = s[:b.start()].rstrip(" ,;:")
    if len(s) <= MAX_TEXT:
        return s
    cut = s[:MAX_TEXT - 3]
    edge = max(cut.rfind(" "), cut.rfind(";"), cut.rfind(","))
    return (cut[:edge] if edge > 0 else cut).rstrip(" ,;:-\u2013\u2022") + "..."


# Structured readers
def ashby_pay(c):
    """Ashby's `compensation` object (job-board API with includeCompensation=true). Salary components
    only: EquityCashValue, EquityPercentage, Commission and Bonus are never salary."""
    if not isinstance(c, dict):
        return None
    comps = []  # (component, its tier's title)
    for tier in c.get("compensationTiers") or []:
        if isinstance(tier, dict):
            comps += [(x, tier.get("title")) for x in tier.get("components") or [] if isinstance(x, dict)]
    if not comps:
        comps = [(x, None) for x in c.get("summaryComponents") or [] if isinstance(x, dict)]
    ranges = [r for r in (_range(x.get("minValue"), x.get("maxValue"), x.get("currencyCode"), _interval(x.get("interval")), title)
                          for x, title in comps if (x.get("compensationType") or "").lower() == "salary") if r]
    if not ranges:
        return None
    summary = c.get("scrapeableCompensationSalarySummary") or c.get("compensationTierSummary")
    return dict(ranges=ranges, summary=summary if isinstance(summary, str) else None)


def greenhouse_pay(items):
    """Greenhouse's `pay_input_ranges` (job list or job with ?pay_transparency=true): min_cents,
    max_cents, currency_type, title ('Annual Base Salary Range:', 'Zone 1 Pay Range' ...)."""
    ranges = []
    for x in items if isinstance(items, list) else []:
        if not isinstance(x, dict):
            continue
        lo, hi = _num(x.get("min_cents")), _num(x.get("max_cents"))
        r = _range(lo / 100 if lo is not None else None, hi / 100 if hi is not None else None,
                   x.get("currency_type"), _interval(x.get("title")), x.get("title"))
        if r:
            ranges.append(r)
    return dict(ranges=ranges, summary=None) if ranges else None


def lever_pay(sr):
    """Lever's `salaryRange` {min, max, currency, interval: 'per-year-salary' | 'per-hour-wage' ...}."""
    if not isinstance(sr, dict):
        return None
    r = _range(sr.get("min"), sr.get("max"), sr.get("currency"), _interval(sr.get("interval")))
    return dict(ranges=[r], summary=None) if r else None


def himalayas_pay(j):
    """Himalayas' search API: minSalary, maxSalary, currency, salaryPeriod ('annual' ...)."""
    if not isinstance(j, dict):
        return None
    r = _range(j.get("minSalary"), j.get("maxSalary"), j.get("currency"), _interval(j.get("salaryPeriod")))
    return dict(ranges=[r], summary=None) if r else None


def jobicy_pay(j):
    """Jobicy's API: salaryMin, salaryMax, salaryCurrency, salaryPeriod ('yearly', 'hourly' ...)."""
    if not isinstance(j, dict):
        return None
    r = _range(j.get("salaryMin"), j.get("salaryMax"), j.get("salaryCurrency"), _interval(j.get("salaryPeriod")))
    return dict(ranges=[r], summary=None) if r else None


# Formatting
_SYMBOL = {"USD": "$", "GBP": "\u00a3", "EUR": "\u20ac", "CAD": "CA$", "AUD": "A$"}
_SUFFIX = {"year": "/yr", "hour": "/hr", "month": "/mo", "week": "/wk", "day": "/day"}


def _k(v):
    """v in thousands with at most 2 decimals when that is exact ('61.25'), else None. Never rounds."""
    k = Decimal(repr(float(v))) / 1000
    if k != k.quantize(Decimal("0.01")):
        return None
    return format(k.quantize(Decimal("0.01")), "f").rstrip("0").rstrip(".")


def _money(v, cur, thousands):
    """The posting's figure exactly: '$61.25K' (thousands) or '$61,250' / '$24.50' (full)."""
    sym = _SYMBOL.get(cur or "USD", f"{cur} ")
    if thousands and v >= 1000:
        return f"{sym}{_k(v)}K"
    d = Decimal(repr(float(v)))
    return f"{sym}{int(d):,}" if d == int(d) else f"{sym}{d.quantize(Decimal('0.01')):,}"


def fmt(lo, hi, cur, interval, explicit=True):
    """'$100K-$120K/yr', '$61.25K/yr', '$61,250-$72,500/yr', '$24.50-$27.75/hr'. Every figure is the
    posting's own, unrounded: thousands with up to 2 decimals when exact, else full dollars for both
    ends. The unit is shown only when the posting gives it (explicit)."""
    thousands = all(v < 1000 or _k(v) is not None for v in (lo, hi))
    body = _money(lo, cur, thousands) if lo == hi else f"{_money(lo, cur, thousands)}-{_money(hi, cur, thousands)}"
    return body + (_SUFFIX.get(interval, "") if explicit else "")


_US = re.compile(r"\b(?:US|USA|U\.S\.(?:A\.)?)\b|\bunited states\b", re.I)


def _names_us(label):
    """True when a tier's label names the US ('US', 'USA', 'U.S.', 'United States'); 'us' the word is not it."""
    if not label:
        return False
    return any(m.group(0) != "us" and m.group(0) != "Us" for m in _US.finditer(label))


def _tiers_text(tiers):
    """comp_text for several regional tiers of one hourly/monthly pay: the US tier when one names the
    US, else the span with how many regions it covers. A merged span is never shown as one range."""
    distinct = {(r["min"], r["max"], r["currency"]) for r in tiers}
    first = tiers[0]
    iv, explicit = first["interval"], first["interval"] is not None
    if len(distinct) == 1:
        return fmt(first["min"], first["max"], first["currency"] or "USD", iv, explicit)
    us = [r for r in tiers if _names_us(r.get("region") or r.get("label"))]
    if len({(r["min"], r["max"], r["currency"]) for r in us}) == 1:  # one US range, never a guess between two
        r = us[0]
        where = f" ({r['region']})" if r.get("region") else " (US)"
        return fmt(r["min"], r["max"], r["currency"] or "USD", iv, explicit) + where
    n = len(distinct)
    curs = {r["currency"] or "USD" for r in tiers}
    if len(curs) == 1:
        lo, hi = min(r["min"] for r in tiers), max(r["max"] for r in tiers)
        return fmt(lo, hi, curs.pop(), iv, explicit) + f" across {n} regions"
    where = f" ({first['region']})" if first.get("region") else ""
    return fmt(first["min"], first["max"], first["currency"] or "USD", iv, explicit) + f"{where}, {n - 1} more regions"


def _annual_usd(r):
    """True when a range is an annual USD salary we may store as min/max. A range with no interval
    counts as annual only when its figures are in the annual band (US postings state salaries so)."""
    if r["currency"] not in (None, "USD"):
        return False
    if r["interval"] not in ("year", None):
        return False
    return ANNUAL_FLOOR <= r["min"] <= r["max"] <= ANNUAL_CEIL


def from_structured(s):
    """The four comp fields from a `*_pay` result, or None when it holds no usable range."""
    if not isinstance(s, dict) or not s.get("ranges"):
        return None
    ranges = s["ranges"]
    annual = [r for r in ranges if _annual_usd(r)]
    lo = int(round(min(r["min"] for r in annual))) if annual else None
    hi = int(round(max(r["max"] for r in annual))) if annual else None
    first = ranges[0]
    text = s.get("summary")
    one_end = first.get("one_end") if len(ranges) == 1 else None
    tiers = [r for r in ranges if r["interval"] == first["interval"]] if not annual else []
    if tiers and len({(r["min"], r["max"], r["currency"]) for r in tiers}) > 1:
        text = _tiers_text(tiers)  # the board's summary merges the tiers into one span
    elif text:
        if first["interval"] not in ("year", None) and not re.search(r"hour|month|week|day|/hr|/mo", text, re.I):
            text = f"{text}{_SUFFIX[first['interval']]}"
    elif annual:
        text = fmt(lo, hi, "USD", annual[0]["interval"], explicit=annual[0]["interval"] is not None)
    else:
        text = fmt(first["min"], first["max"], first["currency"] or "USD", first["interval"],
                   explicit=first["interval"] is not None)
    if one_end:  # the posting gives one end only: never shown as a fixed salary
        if not re.search(r"\b(?:up to|from|starting|at least|at most|min|max|minimum|maximum)\b|\d\s?[kKmM]?\+", text, re.I):
            text = f"{one_end} {text}"
        lo, hi = (None, hi) if one_end == "up to" else (lo, None)
    return dict(comp_text=_clip(text), comp_min_usd=lo, comp_max_usd=hi, comp_source="structured")


# Text parsing
_CUR = r"(?:US\$|USD\s?\$?|CA\$|C\$|CAD\s?\$?|AU\$|A\$|\u00a3|\u20ac|GBP\s?|EUR\s?|\$)"
_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d,]\d)"
_MULT = r"(?:\s?(?:[kK]|[mM]{1,2}|[bB]n?|million|billion|thousand)(?![a-zA-Z]))?"
_RANGE = re.compile(
    rf"(?P<c1>{_CUR})\s?(?P<n1>{_NUM})(?P<m1>{_MULT})"
    rf"(?:\s*(?:-|\u2013|\u2014|to|and)\s*(?P<c2>{_CUR})?\s?(?P<n2>{_NUM})(?P<m2>{_MULT}))?"
    rf"(?P<post>\s?(?:USD|CAD|GBP|EUR|AUD)\b)?")
_PAY_WORD = re.compile(r"\b(salary|salaries|base|compensation|comp|pay|paid|ote|on[- ]target|wages?|earnings|"
                       r"annual(?:ly)?|hourly rate|monthly rate|rate|stipend for this internship)\b", re.I)
# What a figure must not be: it is followed (right away) or preceded (closely) by one of these words.
# A word right after the figure means the figure IS that thing ("$50K Equity"). "+ equity" or
# "plus bonus" after a salary range adds something to the salary; it never hides the range.
_NOT_PAY_AFTER = re.compile(r"^\s*(?:usd\s*)?(?:in\s+|of\s+|worth of\s+|annual\s+|cash\s+|signing\s+|sign[- ]on\s+|"
                            r"one[- ]time\s+|total\s+)?(equity|stock|rsus?|options|bonus|stipend|allowance|budget|"
                            r"reimburse|credit|commission|relocation|arr\b|revenue|in revenue|valuation|series|"
                            r"funding|raise|seed|grant|lifetime|per employee|gift)", re.I)
_NOT_PAY_BEFORE = re.compile(r"(equity|stock|bonus|stipend|allowance|budget|reimburse|commission target|revenue|arr|"
                             r"funding|raised|valuation|series [a-e]|averag\w*|up to an? additional|match|"
                             r"insurance|coverage|premiums?|hra|fsa|hsa|learning)\W*(?:of|is|up to|at)?\W*$", re.I)
_IV_AFTER = re.compile(r"^\s*(?:usd\s*)?(?:(?:/|per|an|a|each)\s*(hour|hr|month|mo|year|yr|annum|week|wk|day)\b|"
                       r"(hourly|monthly|annually|yearly|weekly|daily))", re.I)
_IV_BEFORE = re.compile(r"(hourly|per hour|monthly|per month|weekly|annual|yearly|per year)", re.I)
_IV_WORD = {"hour": "hour", "hr": "hour", "hourly": "hour", "per hour": "hour", "month": "month", "mo": "month",
            "monthly": "month", "per month": "month", "year": "year", "yr": "year", "annum": "year",
            "annually": "year", "yearly": "year", "annual": "year", "per year": "year", "week": "week",
            "wk": "week", "weekly": "week", "day": "day", "daily": "day"}
_CUR_OF = [("US$", "USD"), ("USD", "USD"), ("CA$", "CAD"), ("C$", "CAD"), ("CAD", "CAD"), ("AU$", "AUD"),
           ("A$", "AUD"), ("AUD", "AUD"), ("\u00a3", "GBP"), ("GBP", "GBP"), ("\u20ac", "EUR"), ("EUR", "EUR"), ("$", "USD")]
_CLAUSE = re.compile(r"[;|,\u2022\n]|(?<!U\.S)\.\s+(?=[A-Z])")
# A region label written right after a figure binds to that figure: "$27-$31/hr (US)",
# "$27-$31 per hour in the United States". It is consumed, so it never reads as the next figure's label.
_TRAIL = re.compile(r"\s*(?i:usd\b\s*)?(?i:(?:/|per|an|a|each)\s*(?:hour|hr|month|mo|year|yr|annum|week|wk|day)\b"
                    r"|hourly|monthly|annually|yearly|weekly|daily)?\s*"
                    r"(?:\((?P<paren>[^()]{1,40})\)|(?:in|for)\s+(?:the\s+)?(?P<place>[A-Z][A-Za-z.]*(?:\s[A-Z][A-Za-z.]*){0,3}))")
_MULT_OF = {"k": 1e3, "thousand": 1e3}


def _cur(*marks):
    for m in marks:
        m = (m or "").strip().upper()
        if m and m != "$":
            for k, v in _CUR_OF:
                if m.startswith(k.upper()):
                    return v
    return "USD"


def _mult(m):
    """Multiplier for a figure's suffix; None for millions or billions (never a salary)."""
    m = (m or "").strip().lower()
    if not m:
        return 1.0
    if m in _MULT_OF:
        return _MULT_OF[m]
    return None


def _candidates(text):
    out, prev_end, prev_start_end = [], 0, 0
    for m in _RANGE.finditer(text):
        before = text[max(0, m.start() - 80):m.start()]
        near = text[max(prev_end, m.start() - 40):m.start()]
        after = text[m.end():m.end() + 40]
        prev_end = m.end()
        m1, m2 = _mult(m.group("m1")), _mult(m.group("m2")) if m.group("n2") else 1.0
        if m1 is None or m2 is None:
            continue  # "$12M Series B", "$13 billion industry"
        lo = float(m.group("n1").replace(",", "")) * m1
        hi = float(m.group("n2").replace(",", "")) * m2 if m.group("n2") else lo
        if m.group("n2") and not m.group("m1") and m.group("m2") and lo < 1000:
            lo *= m2  # "$200-$260K": the K covers both ends
        # A figure right after a kept pay figure is the next item of the same list ("US: $27-$31 per
        # hour; Canada: $19-$23 per hour"), so it needs no pay word of its own.
        listed = out and m.start() - prev_start_end <= LIST_GAP
        if not (listed or _PAY_WORD.search(before) or _PAY_WORD.search(after[:25])):
            continue
        if _NOT_PAY_AFTER.search(after) or _NOT_PAY_BEFORE.search(before[-40:]):
            continue
        iv = _IV_AFTER.search(after)
        interval = _IV_WORD[(iv.group(1) or iv.group(2)).lower()] if iv else None
        if interval is None:
            ib = list(_IV_BEFORE.finditer(near))
            interval = _IV_WORD[ib[-1].group(1).lower()] if ib else None
        if lo > hi:
            continue  # not a range we can read; never guess which end is which
        tr = _TRAIL.match(text, m.end())
        trail = (tr.group("paren") or tr.group("place")) if tr else None
        lead = _CLAUSE.split(text[max(prev_start_end, m.start() - 80):m.start()])[-1]
        prev_start_end = tr.end() if tr else m.end()
        out.append(dict(start=m.start(), min=lo, max=hi, interval=interval, label=trail if trail else lead,
                        currency=_cur(m.group("c1"), m.group("c2"), m.group("post"))))
    return out


def from_text(text):
    """The four comp fields from a description's pay line, or None when it states no pay."""
    if not text:
        return None
    text = re.sub(r"\s+", " ", text)
    cands = _candidates(text)
    annual = [c for c in cands if _annual_usd(c)]
    if annual:
        annual = [c for c in annual if c["start"] - annual[0]["start"] <= TIER_SPAN]
        lo = int(round(min(c["min"] for c in annual)))
        hi = int(round(max(c["max"] for c in annual)))
        iv = annual[0]["interval"]
        return dict(comp_text=_clip(fmt(lo, hi, "USD", iv, explicit=iv is not None)),
                    comp_min_usd=lo, comp_max_usd=hi, comp_source="text")
    # An hourly / monthly / non-USD statement keeps its text; min/max stay empty (never converted).
    other = [c for c in cands if c["interval"] in ("hour", "month", "week", "day")
             or (c["currency"] != "USD" and ANNUAL_FLOOR <= c["min"] <= c["max"] and c["interval"] in ("year", None))]
    if other:
        c = other[0]
        tiers = [x for x in other if x["interval"] == c["interval"] and x["start"] - c["start"] <= TIER_SPAN]
        return dict(comp_text=_clip(_tiers_text(tiers)), comp_min_usd=None, comp_max_usd=None, comp_source="text")
    return None


def parse(structured=None, text=None):
    """Structured pay first, else the description text, else four Nones."""
    return from_structured(structured) or from_text(text) or dict(NONE)


def _selftest():
    # Ashby: salary kept; equity/bonus/commission ignored
    ash = ashby_pay({"compensationTierSummary": "$72K - $88K", "compensationTiers": [
        {"title": "US", "components": [
            {"compensationType": "Salary", "minValue": 72000, "maxValue": 88000,
             "currencyCode": "USD", "interval": "1 YEAR"},
            {"compensationType": "Bonus", "minValue": 5000, "maxValue": 10000,
             "currencyCode": "USD", "interval": "1 YEAR"},
            {"compensationType": "EquityCashValue", "minValue": 20000, "maxValue": 30000,
             "currencyCode": "USD", "interval": "1 YEAR"}]}]})
    got = parse(ash, "Salary is $50,000 per year.")
    assert got["comp_min_usd"] == 72000 and got["comp_max_usd"] == 88000
    assert got["comp_source"] == "structured" and "$72K" in got["comp_text"], got

    # Ashby hourly multi-region tiers pick the US tier, or show "across N regions"
    ash_h = ashby_pay({"compensationTiers": [
        {"title": "United States", "components": [
            {"compensationType": "Salary", "minValue": 34, "maxValue": 40,
             "currencyCode": "USD", "interval": "1 HOUR"}]},
        {"title": "Canada", "components": [
            {"compensationType": "Salary", "minValue": 28, "maxValue": 33,
             "currencyCode": "USD", "interval": "1 HOUR"}]}]})
    got = from_structured(ash_h)
    assert got["comp_min_usd"] is None and got["comp_text"] == "$34-$40/hr (United States)", got

    ash_r = ashby_pay({"compensationTiers": [
        {"title": "Tier A", "components": [
            {"compensationType": "Salary", "minValue": 30, "maxValue": 35,
             "currencyCode": "USD", "interval": "1 HOUR"}]},
        {"title": "Tier B", "components": [
            {"compensationType": "Salary", "minValue": 24, "maxValue": 29,
             "currencyCode": "USD", "interval": "1 HOUR"}]}]})
    assert "across 2 regions" in from_structured(ash_r)["comp_text"]

    # Greenhouse: cents to dollars, empty list returns None
    gh = greenhouse_pay([{"min_cents": 6500000, "max_cents": 8000000, "currency_type": "USD",
                          "title": "Annual Base Salary Range"}])
    got = parse(gh)
    assert got == dict(comp_text="$65K-$80K/yr", comp_min_usd=65000, comp_max_usd=80000, comp_source="structured"), got
    gh_no_cur = greenhouse_pay([{"min_cents": 5200000, "max_cents": 6000000, "title": "Base Salary"}])
    assert from_structured(gh_no_cur)["comp_min_usd"] == 52000
    top = from_structured({"ranges": [_range(None, 90000, "USD", "year")]})
    assert (top["comp_text"], top["comp_min_usd"], top["comp_max_usd"]) == ("up to $90K/yr", None, 90000), top
    floor = from_structured({"ranges": [_range(24, None, "USD", "hour")]})
    assert floor["comp_text"] == "from $24/hr", floor
    assert greenhouse_pay([]) is None

    # Lever: annual vs hourly
    lv_y = parse(lever_pay({"min": 84000, "max": 96000, "currency": "USD", "interval": "per-year-salary"}))
    assert lv_y["comp_min_usd"] == 84000 and lv_y["comp_text"] == "$84K-$96K/yr", lv_y
    lv_h = parse(lever_pay({"min": 28.5, "max": 33.75, "currency": "USD", "interval": "per-hour-wage"}))
    assert lv_h["comp_min_usd"] is None and lv_h["comp_max_usd"] is None and lv_h["comp_text"] == "$28.50-$33.75/hr", lv_h

    # Himalayas / Jobicy
    hm = parse(himalayas_pay({"minSalary": 58000, "maxSalary": 70000, "currency": "CAD", "salaryPeriod": "annual"}))
    assert hm["comp_min_usd"] is None and hm["comp_text"] == "CA$58K-CA$70K/yr", hm
    jb = parse(jobicy_pay({"salaryMin": 26, "salaryMax": 31, "salaryCurrency": "GBP", "salaryPeriod": "hourly"}))
    assert jb["comp_min_usd"] is None and jb["comp_text"] == "\u00a326-\u00a331/hr", jb

    # Description text across varied fields
    acct = parse(None, "Base salary is $65,000 - $80,000 per year plus benefits.")
    assert acct == dict(comp_text="$65K-$80K/yr", comp_min_usd=65000, comp_max_usd=80000, comp_source="text"), acct
    nurse = parse(None, "Pay rate: $32-$38/hr depending on shift.")
    assert nurse["comp_min_usd"] is None and nurse["comp_text"] == "$32-$38/hr", nurse
    assert parse(None, "Backed by $12M Series B funding and serving 500 clinics.") == dict(NONE)
    assert parse(None, "Includes a $10,000 signing bonus and $5,000 relocation allowance.") == dict(NONE)
    multi = parse(None, "Hourly rate US: $27-$31/hr; Canada: $19-$23/hr.")
    assert multi["comp_min_usd"] is None and multi["comp_text"] == "$27-$31/hr (US)", multi
    gbp = parse(None, "Annual salary \u00a340,000-\u00a350,000.")
    assert gbp["comp_min_usd"] is None and "\u00a340K-\u00a350K" in gbp["comp_text"], gbp
    assert parse(None, "No pay details listed for this warehouse shift.") == dict(NONE)
    assert parse(None, None) == dict(NONE)
    print("comp.py selftest: OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(_selftest())
    print(__doc__.strip())
