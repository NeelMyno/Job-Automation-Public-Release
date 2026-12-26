#!/usr/bin/env python3
"""comp_parse.py: pay and posted-date parser (pure functions, stdlib only, Python 3.9+).

Reads pay ONLY from the text it is given: it never guesses a figure and never fills a min/max
that the text does not print as annual USD.

API
  parse_pay(text, ctx=None)  -> dict | None
      {"text": short human string (<=120 chars), "min_usd": int|None, "max_usd": int|None,
       "basis": "annual"|"hourly"|"unknown", "currency": "USD"|<code>|None}
      min/max are filled only for annual USD. None when the text states no pay, or opens
      with a "not published / not stated / not printed / none / unverified ..." phrase.
  jd_pay(jd_text, ctx=None)  -> dict | None
      A whole stored jd-*.md: the header comp line first (comp:, > comp:, - comp:,
      **Compensation...**, Comp band (printed), Salary, Pay ...); labels such as company:,
      comparison:, Comparably never match. If no header line yields pay, the body is read,
      accepting a figure only within ~120 chars of a pay word.
  jd_posted(jd_text) -> (YYYY-MM-DD | None, approximate: bool)
      The header's own posted/published date. Header only (before the first '---' line
      after line 0, or the first 40 lines), never the body.
  compk(comp_text) -> int | None
      Annual USD MIN in thousands (floor) from a tracker comp string; None for placeholders,
      "not published"-style text, form-select mentions, hourly and non-USD.

CLI
  python3 scripts/comp_parse.py --selftest     every check, then SELFTEST OK (N checks)
  python3 scripts/comp_parse.py --census [OUT] run over applications/*/jd-*.md
  python3 scripts/comp_parse.py FILE...        print jd_pay / jd_posted per file
"""
import datetime
import glob
import os
import re
import sys

if __name__ == "__main__" and "--selftest" in sys.argv:
    sys.path.insert(0, str(os.path.dirname(os.path.abspath(__file__))))
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

# ---------------------------------------------------------------- tokens
_CUR = (r"US\s?\$|USD\s?\$?|C\$|CA\$|CAD\s?\$?|A\$|AUD\s?\$?|NZ\$|S\$|SGD|\u00a3|GBP|\u20ac|EUR|\u20b9|INR|"
        r"MXN|BRL|R\$|CHF|SEK|PLN|JPY|\u00a5|\$")
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_SUF = r"(?:[kKmMbB](?![A-Za-z])|\s?(?:million|billion|trillion|thousand)\b)"
_SEP = r"\s*(?:-|\u2013|\u2014|\u2012|\u2015|to|and|through|~)\s*"

_RANGE = re.compile(
    r"(?P<c1>" + _CUR + r")?\s?(?P<n1>" + _NUM + r")\s?(?P<s1>" + _SUF + r")?"
    + r"(?:" + _SEP + r"(?P<c2>" + _CUR + r")?\s?(?P<n2>" + _NUM + r")\s?(?P<s2>" + _SUF + r")?)?"
    + r"(?:\s?(?P<c3>USD|CAD|AUD|GBP|EUR|INR|MXN|SGD|CHF)\b)?"
)

_CODE = {"$": "USD", "US$": "USD", "USD": "USD", "USD$": "USD", "C$": "CAD", "CA$": "CAD",
         "CAD": "CAD", "CAD$": "CAD", "A$": "AUD", "AUD": "AUD", "AUD$": "AUD", "NZ$": "NZD",
         "S$": "SGD", "SGD": "SGD", "\u00a3": "GBP", "GBP": "GBP", "\u20ac": "EUR", "EUR": "EUR",
         "\u20b9": "INR", "INR": "INR", "MXN": "MXN", "BRL": "BRL", "R$": "BRL", "CHF": "CHF",
         "SEK": "SEK", "PLN": "PLN", "JPY": "JPY", "\u00a5": "JPY"}

# what may NOT follow an amount (equity, funding, stipends, monthly ...)
_AFTER_BAD = re.compile(
    r"^\s*(?:in\s+|of\s+|worth\s+of\s+)?(?:equity|stock|rsus?\b|options|sign|signing|"
    r"bonus|stipend|credit|relocation|"
    r"lunch|learning|401|in\s+new|in\s+annual|in\s+revenue|revenue|arr\b|in\s+funding|"
    r"funding|valuation|raised|in\s+sales|sales|in\s+assets|assets|aum\b|gmv\b|series|"
    r"seed|round|in\s+venture|in\s+capital|of\s+capital|customers|users|budget|"
    r"allowance|reimbursement|wellness|home\s+office|towards?\b|total\s+comp\w*|\(?tc\)?(?!\w)|in\s+total|"
    r"annual\s+(?:value|learning|stipend|budget|bonus)|value\b)",
    re.I)
_BEFORE_BAD = re.compile(
    r"(?:raised|raising|funding|valuation|valued\s+at|revenue|arr|sales|series\s+[a-h]|"
    r"backed|invested|investment|grant|stipend|bonus\s+of|equity\s+of|budget|allowance|"
    r"save[sd]?|saving|worth|spend|spent|gmv|assets|aum|in\s+equity|sign-?on|signing|"
    r"reimburse\w*|credit\s+of|select|dropdown|desired\s+salary|"
    r"lunch|learning|wellness|home\s+office|relocation|equity)\W{0,4}"
    r"(?:\w+\W{1,3}){0,3}$", re.I)
_BENEFIT_BEFORE = re.compile(r"\b(?:program(?:me)?|stipend|allowance|budget|wellbeing|well-being|wellness|perks?|"
                             r"vouchers?|reimburs\w*|scales\s+to)\b", re.I)
_BENEFIT_AFTER = re.compile(r"^[^.\n]{0,30}?\b(?:for|towards?)\s+(?:[\w-]+\s+){0,2}(?:learning|courses?|education|"
                            r"wellness|wellbeing|home\s+office|equipment|gym|travel|conferences?)\b", re.I)
_HOURLY = re.compile(r"^.{0,30}?(?:/\s?h(?:ou)?r\b|per\s+hour|an\s+hour|hourly|/\s?hour)", re.I)
# a week, two weeks, a day, a shift: real pay, never an annual figure
_PERIOD = re.compile(r"^\s*(?:USD\s*)?(?:(?:/|per|an?|each|every)\s*(week|wk|day|shift|diem)\b|(weekly|daily|bi-?weekly)\b)", re.I)
_PERIOD_BEFORE = re.compile(r"\b(bi-?weekly|weekly|daily|per\s+diem)\s+(?:salary|pay|wage|rate|gross|compensation)s?\b[^.\n]{0,30}$", re.I)
_PERIOD_UNIT = {"week": "/wk", "wk": "/wk", "weekly": "/wk", "day": "/day", "daily": "/day", "diem": "/day",
                "shift": "/shift", "biweekly": " every two weeks"}
_MONTHLY = re.compile(r"^\s*(?:/\s?mo\b|/\s?month|per\s+month|a\s+month|monthly)", re.I)
_LOCAL_CUR = re.compile(r"local\s+currency", re.I)
_CANADA = re.compile(r"(?:canada|canadian|toronto|vancouver|montreal|ontario|british columbia)\W{0,6}(?:\w+\W{1,3}){0,2}$", re.I)

_NEG_OPEN = re.compile(
    r"^(?:not\b|none\b|no\b|n/?a\b|unknown|unverified|unlisted|undisclosed|tbd\b|tba\b|"
    r"competitive\b|see\b|check\b|blank|empty|nothing|null\b|\u2014|\u2013|-\s*$|-$|\?|varies\b|depends\b|"
    r"doe\b)", re.I)
_PLACEHOLDER = re.compile(r"^\s*(?:|\u2014|\u2013|-|n/?a|unknown|tbd|null|none)\s*$", re.I)
_FORM_SELECT = re.compile(r"form\b[^.;]{0,40}\bselect|salary\s+select|select\s+(?:field|menu|"
                          r"dropdown|options?)|desired\s+salary|expected\s+salary", re.I)


_OTHER_WORDS = (r"(?:not\s+to\s+be\s+confused|separate|sibling|third[- ]party|aggregator|glassdoor|"
                r"levels\.fyi|builtin|built\s+in|alert\s+says|estimate|other\s+req|different\s+(?:req|posting|role)|"
                r"companion\s+role|inmail|\bsaid\b|\bsays\b|verbal|on\s+the\s+call)")
_OTHER_PAREN = re.compile(r"\([^()]*" + _OTHER_WORDS + r"[^()]*\)", re.I)
_OTHER_SENT = re.compile(r"(?:(?<=[.;])|(?<=\.\*))\s+[^.;\n]*" + _OTHER_WORDS + r"[^\n]*", re.I)


def _num(n, suf):
    v = float(n.replace(",", ""))
    s = (suf or "").strip().lower()
    if s in ("k", "thousand"):
        v *= 1_000
    elif s in ("m", "million"):
        v *= 1_000_000
    elif s in ("b", "billion"):
        v *= 1_000_000_000
    elif s == "trillion":
        v *= 1_000_000_000_000
    return v


def _clean(text, asides=True):
    t = text.replace("\u00a0", " ").replace("\u2009", " ").replace("\u202f", " ")
    t = t.replace("\\u2013", "\u2013").replace("\\u2014", "\u2014").replace("\\u2022", "\u2022")
    t = re.sub(r"&mdash;|&#8212;", "\u2014", t)
    t = re.sub(r"&ndash;|&#8211;", "\u2013", t)
    t = t.replace("&nbsp;", " ").replace("&amp;", "&")
    t = re.sub(r"\*\*|__|`", "", t)
    # an aside about another posting or a third-party estimate is not this posting's pay
    if asides:
        t = _OTHER_PAREN.sub(" ", t)
        t = _OTHER_SENT.sub(" ", t)
    return t


def _spans(text):
    """Every pay-like amount in text, with what each one is. Rejected tokens are dropped."""
    out = []
    for m in _RANGE.finditer(text):
        n1, n2 = m.group("n1"), m.group("n2")
        c1, c2, c3 = m.group("c1"), m.group("c2"), m.group("c3")
        s1, s2 = m.group("s1"), m.group("s2")
        has_cur = bool(c1 or c2 or c3)
        start, end = m.start(), m.end()
        before = text[max(0, start - 60):start]
        after = text[end:end + 60]
        # bare numbers count only when formatted like money (thousands commas or K)
        if not has_cur:
            okfmt = lambda n, s: bool(re.search(r",\d{3}", n or "")) or (s or "").strip().lower() == "k"  # noqa: E731
            if not (okfmt(n1, s1) and (n2 is None or okfmt(n2, s2))):
                continue
            if n2 is None:
                continue  # a lone bare number is never pay
            if re.search(r"[\d.]$", before) or re.match(r"^[\d]", after):
                continue
        if re.search(r"\d[\d,.]*$", before[-3:]) and not c1:
            continue  # tail of a longer number
        # K / M written once applies to both ends: "$72-88K"
        if n2 is not None:
            if not s1 and s2 and float(n1.replace(",", "")) < 1000:
                s1 = s2
            if s1 and not s2 and float(n2.replace(",", "")) < 1000:
                s2 = s1
        lo = _num(n1, s1)
        hi = _num(n2, s2) if n2 is not None else lo
        # what disqualifies an amount is on ITS line: a separate line with equity text does not veto a valid line
        line_before = before[before.rfind("\n") + 1:]
        if _AFTER_BAD.match(after) or _BEFORE_BAD.search(line_before):
            continue
        # a figure in a benefits sentence is never pay
        sent_before = re.split(r"[.\n]", before)[-1]
        if _BENEFIT_BEFORE.search(sent_before) or _BENEFIT_AFTER.match(after):
            continue
        monthly = (bool(_MONTHLY.match(after)) or bool(re.match(r"^\W{0,3}\(?monthly", after, re.I))
                   or bool(re.search(r"\bmonthly\s+(?:salary|pay|wage|compensation)\b[^.\n]{0,40}$", before, re.I)))
        code = _CODE.get((c1 or c2 or c3 or "").replace(" ", ""), None)
        if c3 and not (c1 or c2):
            code = _CODE.get(c3)
        elif c3:
            code = _CODE.get(c3)  # trailing currency code wins
        if code == "USD" and (c1 or c2 or "").strip() == "$" and not c3 and _CANADA.search(before[-40:]):
            code = "CAD"
        if not has_cur:
            code = None
        if not has_cur and _LOCAL_CUR.search(before):
            code = None
        said_h, said_p = _HOURLY.match(after), _PERIOD.match(after)
        if said_h and said_p and said_p.end() < said_h.end():
            said_h = None  # "$1,500 per week, hourly staff only": the unit right after the figure wins
        hourly = bool(said_h) or bool(re.search(r"(?:hourly|per\s+hour)\W{0,20}$", before, re.I))
        if lo > hi:
            continue
        period = _PERIOD.match(after) or _PERIOD_BEFORE.search(line_before)
        if period and not hourly and not monthly:
            if not has_cur or hi < 50 or re.match(r"^.{0,24}?(?:lunch|credit|stipend|allowance|reimburse)", after, re.I):
                continue
            word = next(g for g in period.groups() if g)
            unit = _PERIOD_UNIT[re.sub(r"[\s-]|per", "", word.lower())]
            out.append({"start": start, "end": end, "lo": lo, "hi": hi, "cur": code,
                        "basis": "period", "unit": unit, "raw": text[start:end].strip()})
            continue
        if monthly:
            if not has_cur or lo < 1000 or re.match(r"^\W{0,3}(?:/\s?mo\w*|per\s+month|a\s+month)\W{0,3}(?:\w+\W+){0,2}(?:lunch|credit|stipend|allowance|reimburse)", after, re.I):
                continue
            basis = "monthly"
        elif hi >= 1000 or (s1 or s2):
            # annual magnitude, whatever a label says
            if code in (None, "USD") and not (15_000 <= lo and hi <= 2_000_000):
                continue
            if code not in (None, "USD") and hi > 1e9:
                continue
            basis = "annual"
        else:
            if not hourly or not has_cur or lo < 5 or hi > 500:
                continue
            basis = "hourly"
        out.append({"start": start, "end": end, "lo": lo, "hi": hi, "cur": code,
                    "basis": basis, "raw": text[start:end].strip()})
    return out


def _money(v, sym="$"):
    """The posting's figure exactly, in full dollars; cents only when the posting prints them.
    Never rounded."""
    return sym + (format(int(v), ",") if v == int(v) else format(v, ",.2f"))


_SYM = {"USD": "$", "EUR": "\u20ac", "GBP": "\u00a3", "INR": "\u20b9", "JPY": "\u00a5"}

# a regional pay tier's label, read from the line before the amount (South Asia before Asia)
_REGION = (("us", r"\bU\.?S\.?A?\b(?!\s*D\b)|\bUnited\s+States\b|\bAmerican?\b|\bNorth\s+America"),
           ("canada", r"\bCanad(?:a|ian)\b"),
           ("latam", r"\bLATAM\b|\bLatin\s+America"),
           ("europe", r"\bEurop(?:e|ean)\b|\bEMEA\b|\bEU\b|\bU\.?K\.?(?!\w)|\bUnited\s+Kingdom\b|\bBrit(?:ain|ish)\b"),
           ("south_asia", r"\bSouth\s+Asian?\b|\bIndian?\b"),
           ("apac", r"\bAPAC\b|\bAsia[- ]Pacific\b|\bAsia\b"),
           ("middle_east", r"\bMiddle\s+East(?:ern)?\b|\bMENA\b"))
_REGION_ORDER = [g for g, _ in _REGION]
_REGION_NAME = {"us": "US", "canada": "Canada", "latam": "LATAM", "europe": "Europe", "south_asia": "South Asia",
                "apac": "APAC", "middle_east": "Middle East"}


def _regions(s):
    """The region groups named in s."""
    out, rest = [], s or ""
    for g, rx in _REGION:
        if re.search(rx, rest, re.I):
            out.append(g)
            rest = re.sub(rx, " ", rest, flags=re.I)
    return out


_TRAIL_PAREN = re.compile(r"^\s*(?:/\s?h(?:ou)?r\b|per\s+hour|an\s+hour|hourly|USD|/\s?yr\b|per\s+year|\s)*"
                          r"\(([^()]{1,60})\)")


def _tier_label(text, s, spans):
    """The label that belongs to this amount, never a neighbour's: a parenthesis right after it ("$24-$29/hr (US)"),
    else the words before it back to the previous amount, a line break or a ';' ("US: $24-$29/hr; India: ...")."""
    nxt = min([x["start"] for x in spans if x["start"] >= s["end"]] + [len(text)])
    m = _TRAIL_PAREN.match(text[s["end"]:nxt])
    if m and _regions(m.group(1)):
        return m.group(1)
    prev = max([x["end"] for x in spans if x["end"] <= s["start"]] + [0])
    seg = text[prev:s["start"]]
    cut = max(seg.rfind("\n"), seg.rfind(";"))
    seg = seg[cut + 1:]
    # a parenthesis that closes the previous amount belongs to it
    seg = re.sub(r"^\s*\([^()]*\)", " ", seg)
    return seg


def _range_text(s, unit):
    sym = _SYM.get(s["cur"] or "", (s["cur"] or "") + " ")
    return (_money(s["lo"], sym) if s["lo"] == s["hi"] else
            "%s-%s" % (_money(s["lo"], sym), _money(s["hi"], sym))) + unit


def _tiers(spans, text, ctx):
    """Several hourly ranges each labelled with a region. Kept: the one tier whose region the context
    names (the row's location and title; with no region named there, the US tier). Else every tier is
    counted and the USD span is stated as "across N regions", never one merged span presented as one
    range. None when the spans are not regional tiers."""
    if len({(s["lo"], s["hi"], s["cur"]) for s in spans}) < 2:
        return None
    lab = [(s, _regions(_tier_label(text, s, spans))) for s in spans]
    if sum(1 for _, g in lab if g) < 2:
        return None
    want = set(_regions(ctx)) or {"us"}
    hit = [(s, g) for s, g in lab if g and want & set(g)]
    if len({(s["lo"], s["hi"], s["cur"]) for s, _ in hit}) == 1:
        s, g = hit[0]
        name = _REGION_NAME[min(want & set(g), key=_REGION_ORDER.index)]
        return {"text": _range_text(s, "/hr") + " (%s)" % name, "min_usd": None, "max_usd": None,
                "basis": "hourly", "currency": s["cur"]}
    tiers = {(s["lo"], s["hi"], s["cur"]) for s, g in lab if g}
    usd = [s for s, g in lab if g and s["cur"] == "USD"]
    other = len({x for x in tiers if x[2] != "USD"})
    if not usd:
        return {"text": "hourly pay across %d regions, none in USD" % len(tiers), "min_usd": None, "max_usd": None,
                "basis": "hourly", "currency": None}
    lo, hi = min(s["lo"] for s in usd), max(s["hi"] for s in usd)
    t = "%s-%s/hr across %d regions" % (_money(lo), _money(hi), len(tiers))
    if other:
        t += " (%d not in USD)" % other
    return {"text": t, "min_usd": None, "max_usd": None, "basis": "hourly", "currency": "USD"}


def _snippet(text, s):
    """The amount with its own words around it, cut at the end of its line and before a bullet, never mid-word."""
    ls = text.rfind("\n", 0, s["start"]) + 1
    le = text.find("\n", s["end"])
    le = len(text) if le < 0 else le
    a, b = max(ls, s["start"] - 30), min(le, s["end"] + 30)
    left, right = text[a:s["start"]], text[s["end"]:b]
    m = re.search(r"(?:^|\s)[-\u2022*\u00b7]\s", right)
    if m:
        right = right[:m.start()]
    elif b < le and re.match(r"\w", text[b:b + 1]) and re.search(r"\w$", right):
        right = right[:right.rfind(" ")] if " " in right else ""
    if a > ls and re.match(r"\w", text[a - 1:a]) and re.match(r"\w", left):
        left = left[left.find(" ") + 1:] if " " in left else ""
    snip = re.sub(r"\s+", " ", left + text[s["start"]:s["end"]] + right).strip(" -\u2022*\u00b7,;:")
    return snip if len(snip) <= 120 else snip[:119] + "\u2026"


def _aggregate(spans, text, ctx=None):
    if not spans:
        return None
    usd_a = [s for s in spans if s["cur"] == "USD" and s["basis"] == "annual"]
    if usd_a:
        lo = min(s["lo"] for s in usd_a)
        hi = max(s["hi"] for s in usd_a)
        t = (_money(lo) if lo == hi else "%s-%s" % (_money(lo), _money(hi))) + "/yr"
        if len(usd_a) > 1 and len({(s["lo"], s["hi"]) for s in usd_a}) > 1:
            t += " (across %d ranges)" % len({(s["lo"], s["hi"]) for s in usd_a})
        return {"text": t, "min_usd": int(lo), "max_usd": int(hi), "basis": "annual", "currency": "USD"}
    hourly = [s for s in spans if s["basis"] == "hourly"]
    if any(s["cur"] == "USD" for s in hourly):
        tier = _tiers(hourly, text, ctx)
        if tier:
            return tier
    usd_h = [s for s in hourly if s["cur"] == "USD"]
    if usd_h:
        lo, hi = min(s["lo"] for s in usd_h), max(s["hi"] for s in usd_h)
        t = (_money(lo) if lo == hi else "%s-%s" % (_money(lo), _money(hi))) + "/hr"
        return {"text": t, "min_usd": None, "max_usd": None, "basis": "hourly", "currency": "USD"}
    s = spans[0]
    if s["basis"] == "monthly" and s["cur"] == "USD":
        return {"text": _range_text(s, "/mo"), "min_usd": None, "max_usd": None, "basis": "unknown", "currency": "USD"}
    if s["basis"] == "period" and s["cur"] == "USD":
        return {"text": _range_text(s, s["unit"]), "min_usd": None, "max_usd": None, "basis": "unknown", "currency": "USD"}
    return {"text": _snippet(text, s), "min_usd": None, "max_usd": None,
            "basis": s["basis"] if s["basis"] in ("annual", "hourly") else "unknown",
            "currency": s["cur"]}


def _strip_lead(t):
    return re.sub(r'^[\s>*_\-\u2013\u2022:"\u201c\u201d\'(]+', "", t)


def parse_pay(text, ctx=None):
    """Pay stated in free text (a comp field, a header comp line, a body window). `ctx`, the row's location and
    title, picks the regional tier when hourly pay is printed per region (_tiers)."""
    if not text or not text.strip():
        return None
    t = _clean(text)
    head = _strip_lead(t)
    if _PLACEHOLDER.match(head) or _NEG_OPEN.match(head):
        return None
    if _FORM_SELECT.search(t):
        # a form's own salary picker is not the posting's pay; keep only spans before it
        t = t[:_FORM_SELECT.search(t).start()]
    return _aggregate(_spans(t), t, ctx)


# ---------------------------------------------------------------- JD files
_LABEL = re.compile(
    r"(?:^|[\s*\u00b7|(>\-])(?P<lab>(?:comp(?:ensation)?(?:_\w+)?|salary|pay|base\s+pay|base\s+salary|"
    r"hiring\s+range|pay\s+transparency(?:\s+range)?|ote)\b[^:\n]{0,60}?):", re.I)
_LABEL_BAD = re.compile(r"note|check|research|sibling|companion|rationale|negotiat|expectation|"
                        r"history|comparison|ask\b|plan\b|strategy|answer|question|field\s+on\s+the\s+form", re.I)


def _split(jd_text):
    lines = jd_text.split("\n")
    end = min(40, len(lines))
    for i, l in enumerate(lines[:40]):
        if i > 0 and l.strip() == "---":
            end = i
            break
    return lines[:end], lines[end:]


def _header_value(line, nxt):
    s = line.strip()
    if s.startswith("|"):
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) >= 2 and re.match(r"^\W*(comp(?:ensation)?|salary|pay)\b", cells[0], re.I) \
                and not _LABEL_BAD.search(cells[0]):
            return cells[1]
        return None
    m = _LABEL.search(s)
    if not m:
        b = re.search(r"(?:^|\u00b7)\s*comp(?:ensation)?\s+(?=\$)", s, re.I)
        return s[b.end():] if b else None
    if _LABEL_BAD.search(m.group("lab")):
        return None
    val = s[m.end():]
    if not _strip_lead(_clean(val)).strip():
        val = nxt or ""
    return val


_PAY_WORD = re.compile(r"salary|\bbase\b|compensation|pay\s+range|\bpay\b|\bote\b|on-target|"
                       r"\bannual(?:ly)?\b|per\s+year|/\s?yr\b|/\s?year\b|a\s+year|hiring\s+range|"
                       r"\bwage|hourly|per\s+hour", re.I)


def jd_pay(jd_text, ctx=None):
    if not jd_text:
        return None
    head, body = _split(jd_text)
    for i, line in enumerate(head):
        nxt = next((h for h in head[i + 1:] if h.strip()), "")
        val = _header_value(line, nxt)
        if val is None:
            continue
        r = parse_pay(val, ctx)
        if r:
            return r
    btxt = _clean("\n".join(body))
    pw = [m.start() for m in _PAY_WORD.finditer(btxt)]
    if not pw:
        return None
    keep = []
    for s in _spans(btxt):
        if any(-120 <= s["start"] - p <= 120 for p in pw):
            line_start = btxt.rfind("\n", 0, s["start"]) + 1
            seg = btxt[line_start:s["start"]]
            if _FORM_SELECT.search(seg):
                continue
            keep.append(s)
    return _aggregate(keep, btxt, ctx)


_ISO = re.compile(r"(?<!\d)(20\d\d)-(\d\d)-(\d\d)")
_MON = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),\s+(20\d\d)\b")
_POST_LABEL_ANY = re.compile(
    r"(?:^|[\s*\u00b7|(>\-])(?P<lab>(?:date\s*)?(?:posted|published|first.published|publishedat|dateposted)"
    r"\b[^:|\n]{0,40}?)(?::|\|)", re.I)
_DATE_SKIP = re.compile(r"(?:viewed|fetched|fetch|as\s+of|pulled|updated(?:_at)?|accessed|closes|"
                        r"end\s?date|deadline|re-?verified|verified|checked|dossier|today)\W{0,12}$", re.I)
_APPROX = re.compile(r"~|approx|\babout\b|around|estimat|circa|unverified|per\s+lead|roughly", re.I)
_REL = re.compile(r"(\d+)\+?\s+(day|week|month)s?\s+ago|\b(yesterday|today)\b", re.I)
_FETCH_LABEL = re.compile(r"^[>\-*\s]*\**(?:fetched|pulled|captured|retrieved)\b", re.I)


def jd_posted(jd_text):
    if not jd_text:
        return (None, False)
    head, _ = _split(jd_text)
    fetched = None
    for line in head:
        if _FETCH_LABEL.match(_clean(line, asides=False)):
            d = _ISO.search(line)
            if d:
                fetched = datetime.date(int(d.group(1)), int(d.group(2)), int(d.group(3)))
                break
    for raw in head:
        line = _clean(raw, asides=False)
        m = _POST_LABEL_ANY.search(line)
        if not m or re.search(r"media|sibling|updated", m.group("lab"), re.I):
            continue
        val = line[m.end():]
        if re.match(r"^\W*not\s+(?:printed|shown|stated|published)|^\W*unknown|^\W*none", val, re.I):
            continue
        for d in _ISO.finditer(val):
            if _DATE_SKIP.search(val[:d.start()][-40:]):
                continue
            approx = bool(_APPROX.search(val[max(0, d.start() - 40):d.start()]))
            return ("%s-%s-%s" % d.groups(), approx)
        for d in _MON.finditer(val):
            if _DATE_SKIP.search(val[:d.start()][-40:]):
                continue
            mon = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
            mi = mon.index(d.group(1)[:3].lower()) + 1
            approx = bool(_APPROX.search(val[max(0, d.start() - 40):d.start()]))
            return ("%s-%02d-%02d" % (d.group(3), mi, int(d.group(2))), approx)
        r = _REL.search(val)
        if r and fetched:
            if r.group(3):
                days = 1 if r.group(3).lower() == "yesterday" else 0
            else:
                n = int(r.group(1))
                days = n * {"day": 1, "week": 7, "month": 30}[r.group(2).lower()]
            return ((fetched - datetime.timedelta(days=days)).isoformat(), True)
    return (None, False)


def compk(comp_text):
    if comp_text is None:
        return None
    r = parse_pay(str(comp_text))
    if not r or r["basis"] != "annual" or r["currency"] != "USD" or r["min_usd"] is None:
        return None
    return r["min_usd"] // 1000


def _today_iso():
    try:
        import config
        return config.local_now().date().isoformat()
    except Exception:
        return datetime.date.today().isoformat()


# ---------------------------------------------------------------- selftest
def _selftest():
    checks = []

    def eq(name, got, want):
        checks.append((name, got == want, got, want))

    def mm(t, ctx=None):
        r = parse_pay(t, ctx)
        return None if r is None else (r["min_usd"], r["max_usd"], r["basis"], r["currency"])

    # Annual USD ranges and single figures across varied fields (accounting, teaching, trades, sales, logistics)
    eq("staff accountant annual range", mm("$68,000 - $84,000 per year"), (68000, 84000, "annual", "USD"))
    eq("high school teacher single annual", mm("Annual salary: $54,200"), (54200, 54200, "annual", "USD"))
    eq("shared K suffix across range", mm("$72-88K"), (72000, 88000, "annual", "USD"))
    eq("exact dollars never rounded", parse_pay("$51,275-$58,610/yr")["text"], "$51,275-$58,610/yr")
    eq("compk floors annual USD min in thousands", compk("$47.8K-$53K/yr"), 47)
    eq("compk exact dollars", compk("$61,900-$75,000/yr"), 61)

    # Non-pay exclusions (equity, bonus, 401k, stipend, funding, sales, benefits)
    eq("equity excluded", parse_pay("$40,000 in equity"), None)
    eq("signing bonus excluded", parse_pay("$5,000 sign-on bonus"), None)
    eq("401k match excluded", parse_pay("$4,000 401(k) match"), None)
    eq("learning stipend excluded", parse_pay("$600 toward a trade class each spring"), None)
    eq("company revenue excluded", parse_pay("Company reached $12M in annual revenue"), None)
    eq("funding round excluded", parse_pay("Raised $25M Series A funding"), None)
    eq("store sales excluded", parse_pay("Manages $3M in sales"), None)
    eq("equity line does not block pay line", mm("Equity: $20,000 in stock options\nBase pay: $62,000-$74,000/yr"),
       (62000, 74000, "annual", "USD"))

    # Hourly (nursing, retail, trades, logistics)
    eq("nurse hourly range", mm("$34-$42/hr"), (None, None, "hourly", "USD"))
    eq("retail shift hourly single", mm("$28/hr"), (None, None, "hourly", "USD"))
    eq("hourly compk is None", compk("$34-$42/hr"), None)

    # Monthly (returns basis unknown, compk None)
    monthly = parse_pay("$5,200-$6,100 per month")
    eq("monthly salary basis unknown", (monthly["basis"], monthly["min_usd"], monthly["currency"]), ("unknown", None, "USD"))
    for said, shown in (("Pay: $1,500 per week", "$1,500/wk"), ("$2,000-$2,400 weekly", "$2,000-$2,400/wk"),
                        ("Weekly gross pay: $15,000", "$15,000/wk"), ("$350 per day", "$350/day"), ("$600/shift", "$600/shift")):
        got = parse_pay(said)
        eq(f"{said!r} keeps its own period", (got and got["text"], got and got["min_usd"], compk(said)), (shown, None, None))
    eq("monthly compk is None", compk("$5,200-$6,100 per month"), None)

    # Non-USD and local currency
    eq("CAD salary has no USD min", mm("CAD $78,000 - $92,000/yr"), (None, None, "annual", "CAD"))
    eq("EUR salary has no USD min", mm("\u20ac48,000 - \u20ac56,000"), (None, None, "annual", "EUR"))
    eq("GBP salary has no USD min", mm("\u00a342,000 - \u00a350,000"), (None, None, "annual", "GBP"))
    eq("INR salary has no USD min", mm("\u20b9800,000 - \u20b91,200,000"), (None, None, "annual", "INR"))
    eq("trailing CAD overrides $", mm("$90,000-$110,000 CAD"), (None, None, "annual", "CAD"))
    eq("local currency bare range has no USD min", mm("paid in local currency: 50,000-65,000"), (None, None, "annual", None))
    eq("non-USD compk is None", compk("CAD $78,000-$92,000/yr"), None)

    # Regional hourly tiers
    tiers = "Canada: $21-$25/hr; US: $24-$29/hr"
    abroad = "India: $9-$12/hr; US: $24-$29/hr; Europe: \u20ac17-\u20ac20/hr"
    eq("tier picks US by default", parse_pay(tiers)["text"], "$24-$29/hr (US)")
    eq("tier picks Europe from context", parse_pay(abroad, "Berlin, Germany (Europe)")["text"], "\u20ac17-\u20ac20/hr (Europe)")
    eq("tier picks India from context", parse_pay(abroad, "India remote")["text"], "$9-$12/hr (South Asia)")
    eq("tier picks Canada from context", parse_pay(tiers, "Toronto, Canada")["text"], "CAD 21-CAD 25/hr (Canada)")
    eq("multi-region context reports across N regions",
       "across 3 regions" in parse_pay(abroad, "US or Europe")["text"], True)

    # Negative openers and placeholders
    for neg in ("not stated", "TBD", "competitive", "\u2014", "n/a", "desired salary select field: $70,000"):
        eq(f"negative opener {neg!r} -> None", parse_pay(neg), None)
    eq("form-select mention stripped after pay", mm("Base $60,000-$70,000; form dropdown select $95,000"),
       (60000, 70000, "annual", "USD"))

    # Third-party / sibling-req asides ignored
    eq("third-party paren ignored", parse_pay("not stated (Glassdoor estimate $95,000-$110,000)"), None)
    eq("other req sentence ignored", parse_pay("TBD. Separate sibling req pays $71,000-$79,000."), None)
    eq("verbal estimate ignored", parse_pay("not listed (said $80,000 on the call)"), None)

    # jd_pay: header shapes, false labels skipped, body fallback proximity
    eq("YAML header comp", jd_pay("company: Acme Freight\ncomp: $58,000-$66,000\n---\nWarehouse supervisor.")["min_usd"], 58000)
    eq("bold header compensation", jd_pay("**Compensation:** $74,000-$89,000\n---\nSales account lead.")["min_usd"], 74000)
    eq("markdown table header pay", jd_pay("| Field | Value |\n| Pay | $48,500-$55,000 |\n---\nBookkeeper.")["min_usd"], 48500)
    eq("skips company: and comparison:", jd_pay("company: $100,000,000 corp\ncomparison: $99,000\n---\nNo pay listed."), None)
    eq("body fallback near pay word", jd_pay("Role: Electrician\n---\nHourly wage is $32-$38/hr for licensed trades.")["basis"], "hourly")
    eq("body fallback rejects far figure", jd_pay("Role: Store Manager\n---\nStore handles $250,000 " + ("word " * 40) + "salary TBD."), None)

    # jd_posted: ISO, timestamp, month-name, First published, skips viewed/updated/fetched, approx, relative
    eq("posted ISO", jd_posted("Posted: 2026-04-12\n---\nBody"), ("2026-04-12", False))
    eq("posted timestamp", jd_posted("publishedAt: 2026-04-15T14:22:00Z\n---\nBody"), ("2026-04-15", False))
    eq("posted month name", jd_posted("Date posted: May 3, 2026\n---\nBody"), ("2026-05-03", False))
    eq("first published", jd_posted("First published: 2026-03-19\n---\nBody"), ("2026-03-19", False))
    eq("skips viewed/updated/fetched", jd_posted("Fetched: 2026-05-01\nUpdated: 2026-04-28\nPosted: viewed 2026-05-01\n---\nBody"), (None, False))
    eq("approx flag on about/~", jd_posted("Posted: ~2026-04-10\n---\nBody"), ("2026-04-10", True))
    eq("approx flag on word about", jd_posted("Posted: about Apr 8, 2026\n---\nBody"), ("2026-04-08", True))
    eq("relative date from Fetched", jd_posted("Fetched: 2026-05-10\nPosted: 3 days ago\n---\nBody"), ("2026-05-07", True))
    eq("never reads posted from body", jd_posted("Role: Nurse\n---\nPosted: 2026-04-01\n"), (None, False))
    eq("comp_parse escapes dashes", "\\u2014" in _NEG_OPEN.pattern and "\\u2013" in _SEP, True)

    bad = [x for x in checks if not x[1]]
    for name, _, got, want in bad:
        print("FAIL %s: got %r want %r" % (name, got, want))
    if bad:
        print("SELFTEST FAILED (%d/%d)" % (len(bad), len(checks)))
        return 1
    print("SELFTEST OK (%d checks)" % len(checks))
    return 0


def _census(out_path=None):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    files = sorted(glob.glob(os.path.join(root, "applications", "*", "jd-*.md")))
    files = [p for p in files if os.path.basename(p) != "jd-map.md"]
    c = {"annual_usd": 0, "hourly": 0, "other": 0, "none": 0, "posted": 0, "posted_approx": 0}
    rows = []
    for p in files:
        t = open(p, encoding="utf-8", errors="replace").read()
        r = jd_pay(t)
        d, a = jd_posted(t)
        if r is None:
            k = "none"
        elif r["basis"] == "annual" and r["currency"] == "USD":
            k = "annual_usd"
        elif r["basis"] == "hourly":
            k = "hourly"
        else:
            k = "other"
        c[k] += 1
        if d:
            c["posted"] += 1
            c["posted_approx"] += a
        rel = os.path.relpath(p, root)
        rows.append("%s\t%s\t%s\t%s\t%s" % (rel, k, r["text"] if r else "-", d or "-", "approx" if a else ""))
    lines = ["comp_parse census, %s" % _today_iso(),
             "files read: %d" % len(files),
             "pay found: annual USD %d / hourly %d / other currency or unknown %d / none %d"
             % (c["annual_usd"], c["hourly"], c["other"], c["none"]),
             "posted found: %d (approximate %d)" % (c["posted"], c["posted_approx"]), ""] + rows
    text = "\n".join(lines) + "\n"
    if out_path:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        open(out_path, "w", encoding="utf-8").write(text)
    print("\n".join(lines[:4]))
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["--selftest"]:
        sys.exit(_selftest())
    if a[:1] == ["--census"]:
        sys.exit(_census(a[1] if len(a) > 1 else None))
    for p in a:
        t = open(p, encoding="utf-8", errors="replace").read()
        print(p, jd_pay(t), jd_posted(t))
