#!/usr/bin/env python3
"""rewrite_check.py: check whether copy labeled "rewritten" is actually new or mostly old lines.

Compares every quoted string of 4+ words in each file now against `--old <commit>` (comments,
case, HTML tags and punctuation ignored; anchors and paths ignored):
  same   exact normalized word sequence from the old version
  light  at least 70% of an old line's words in order (SequenceMatcher ratio >= 0.7)

Exits 1 when same + light exceeds --max percent (default 15) in any file; exits 2 when a file
or commit cannot be read or contains no copy lines. Measures how much changed, not how it sounds.

Usage:
  python3 scripts/rewrite_check.py --repo <repo> --old <commit> [--max 15] <file> [<file> ...]
  python3 scripts/rewrite_check.py --selftest
"""
from __future__ import annotations

import argparse
import difflib
import pathlib
import re
import subprocess
import sys

if __name__ == "__main__" and "--selftest" in sys.argv:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

QUOTED = re.compile(r"'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`|\"((?:[^\"\\\n]|\\.)*)\"")


def key(s: str) -> list[str]:
    s = s.replace("\\'", "'").replace("\u2019", "'")
    return re.sub(r"[^a-z0-9']+", " ", re.sub(r"<[^>]+>", " ", s).lower()).split()


def lines(text: str) -> dict[tuple[str, ...], str]:
    text = re.sub(r"(^|\s)//[^\n]*", "", re.sub(r"/\*.*?\*/", "", text, flags=re.S))
    found: dict[tuple[str, ...], str] = {}
    for m in QUOTED.findall(text):
        s = "".join(m)
        k = key(s)
        if len(k) >= 4 and not re.fullmatch(r"[#/]\S+", s):  # an anchor or path is not copy
            found.setdefault(tuple(k), s)
    return found


def compare(old: str, new: str) -> tuple[int, list[str], list[str]]:
    o, n = lines(old), lines(new)
    same: list[str] = []
    light: list[str] = []
    for k, s in n.items():
        if k in o:
            same.append(s)
        elif any(difflib.SequenceMatcher(None, k, p, autojunk=False).ratio() >= 0.7 for p in o):
            light.append(s)
    return len(n), same, light


def selftest() -> int:
    old = (
        "head: 'The morning shift handoff binder missed two medication changes on Tuesday.', "
        "b: 'I built a one-page close checklist for the accounting desk first.'"
    )
    n, same, light = compare(
        old,
        "head: 'The morning shift handoff binder missed two medication changes on Friday.', "
        "b: 'I built a one-page close checklist for the accounting desk first.'",
    )
    assert (n, len(same), len(light)) == (2, 1, 1), (n, same, light)

    n, same, light = compare(
        old,
        "head: 'Every freight ticket now carries the dock bay number on top.', "
        "// 'I built a one-page close checklist for the accounting desk first.' "
        "'#the-morning-shift-handoff-binder-missed'",
    )
    assert (n, len(same), len(light)) == (1, 0, 0), (n, same, light)

    # Smart apostrophes and inline HTML tags normalize to the same key.
    n, same, light = compare(
        "note: 'We didn\u2019t close the <b>register</b> before the last bus left.'",
        "note: \"We didn't close the register before the last bus left.\"",
    )
    assert (n, len(same), len(light)) == (1, 1, 0), (n, same, light)

    # CLI check against a throwaway git repo in a temp directory.
    import shutil
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        repo = pathlib.Path(td)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
        target = repo / "copy.js"
        target.write_text("const a = 'The bakery opens at five sharp every Tuesday morning.';\n", encoding="utf-8")
        subprocess.run(["git", "add", "copy.js"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "old"], cwd=repo, check=True)
        old_rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        # Same line -> exit 1
        r1 = subprocess.run([sys.executable, __file__, "--repo", str(repo), "--old", old_rev, "copy.js"],
                            capture_output=True, text=True)
        assert r1.returncode == 1 and "NOT REWRITTEN" in r1.stdout, (r1.returncode, r1.stdout)
        # Rewritten line -> exit 0
        target.write_text("const a = 'Retail clerks count the cash drawer before locking up.';\n", encoding="utf-8")
        r2 = subprocess.run([sys.executable, __file__, "--repo", str(repo), "--old", old_rev, "copy.js"],
                            capture_output=True, text=True)
        assert r2.returncode == 0 and "ok  copy.js" in r2.stdout, (r2.returncode, r2.stdout)
        # Missing file -> exit 2
        r3 = subprocess.run([sys.executable, __file__, "--repo", str(repo), "--old", old_rev, "missing.js"],
                            capture_output=True, text=True)
        assert r3.returncode == 2, (r3.returncode, r3.stdout)
        # No copy lines -> exit 2
        empty_f = repo / "empty.js"
        empty_f.write_text("const x = 1;\n", encoding="utf-8")
        subprocess.run(["git", "add", "empty.js"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "empty"], cwd=repo, check=True)
        r4 = subprocess.run([sys.executable, __file__, "--repo", str(repo), "--old", old_rev, "empty.js"],
                            capture_output=True, text=True)
        assert r4.returncode == 2, (r4.returncode, r4.stdout)
        # Copy only in the new file -> nothing to compare with -> exit 2
        empty_f.write_text("const a = 'Retail clerks count the cash drawer before locking up.';\n", encoding="utf-8")
        r5 = subprocess.run([sys.executable, __file__, "--repo", str(repo), "--old", "HEAD", "empty.js"],
                            capture_output=True, text=True)
        assert r5.returncode == 2 and "old file" in r5.stdout, (r5.returncode, r5.stdout)

    assert shutil.which("git") is not None
    print("rewrite_check selftest: ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--old")
    ap.add_argument("--max", type=float, default=15)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.old or not a.files:
        ap.error("--old and at least one file are needed")
    bad = False
    for f in a.files:
        r = subprocess.run(["git", "-C", a.repo, "show", f"{a.old}:{f}"], capture_output=True, text=True)
        p = pathlib.Path(a.repo) / f
        if r.returncode or not p.is_file():
            print(f"{f}: can't read it: {r.stderr.strip() or 'no such file now'}")
            return 2
        n, same, light = compare(r.stdout, p.read_text(encoding="utf-8", errors="replace"))
        if not n or not compare("", r.stdout)[0]:
            print(f"{f}: no copy lines found in the {'new' if not n else 'old'} file")
            return 2
        kept = 100 * (len(same) + len(light)) / n
        over = kept > a.max
        bad |= over
        print(f"{'NOT REWRITTEN' if over else 'ok'}  {f}: {n} lines, {len(same)} same, {len(light)} light edit, {kept:.0f}% old")
        if over:
            for tag, group in (("same", same), ("light", light)):
                for s in group[:5]:
                    print(f"    {tag}: {s[:110]}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
