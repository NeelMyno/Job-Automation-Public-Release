#!/usr/bin/env python3
"""File job documents handed over from ~/Downloads or ~/Desktop, only when the user asks.

Filing means MOVE: a verified copy in its repo home, and the original sent to the Trash.
Nothing scans ~/Downloads or ~/Desktop automatically unless the user sets
FILE_INBOX_CHECK = True in scripts/config.py.

    file_inbox.py take SRC [DEST]   move one file: same bytes already in the repo -> only trash SRC;
                                    else copy to DEST (a repo file or folder), verify SHA-256, then trash SRC
    file_inbox.py scan              job-looking files from the last 14 days still loose (names only, never contents)
    file_inbox.py --selftest

Escape for a file that should stay in place: a reply line 'Left in place: <why>'.
Trash, never permanently delete: the user can restore a file from Trash.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if __name__ == "__main__" and "--selftest" in sys.argv:  # a throwaway copy that holds none of your files
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

REPO = Path(__file__).resolve().parent.parent
LOOSE = [Path.home() / "Downloads", Path.home() / "Desktop"]
HOMES = ("applications", "knowledge-base", "resume", "ops", "projects")
JOB_NAME = re.compile(
    r"(?i)(?:^|[\W_])(?:jd|resume|r\u00e9sum\u00e9|cv|cover[\W_]*letter|job[\W_]*desc\w*"
    r"|posting|application|recruiter|interview|take[\W_]*home|assessment|offer)(?:[\W_]|$)"
)
SECRET = re.compile(r"(?i)(?:^\.?env\b|\.env|env\.local|_key\b|\.pem$|\.key$|password|credential|secret)")
STAYS = re.compile(r"^\s*(?:\*\*)?Left in place(?:\*\*)?\s*:", re.I | re.M)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def named_files(text: str, roots=None) -> list[Path]:
    """Files under a loose folder that the text names (quoted, backslash-escaped or bare) and that still exist."""
    out: list[Path] = []
    for root in roots or LOOSE:
        root_str = str(root)
        for m in re.finditer(re.escape(root_str) + "/", text or ""):
            line = text[m.start():].split("\n", 1)[0]
            for end in range(len(line), len(root_str) + 1, -1):
                if end < len(line) and line[end] not in " '\"`),;:.!?":
                    continue
                raw = line[:end]
                p = next((q for q in (Path(raw), Path(re.sub(r"\\(.)", r"\1", raw))) if q.is_file()), None)
                if p:
                    if p not in out:
                        out.append(p)
                    break
    return out


def stop_findings(text: str, reply: str, roots=None) -> list[str]:
    """Warn when the user's message named a file still sitting in a loose folder."""
    if reply and STAYS.search(reply):
        return []
    left = named_files(text, roots)
    if not left:
        return []
    return [
        "loose files: the user named " + "; ".join(str(p) for p in left)
        + " and it is still there. Ask before moving it to its home (STRUCTURE.md) with "
        "`python3 scripts/file_inbox.py take '<file>' <repo path>`, or end the reply with "
        "a line 'Left in place: <why>'."
    ]


def twin(src: Path, repo: Path) -> Path | None:
    size, want = src.stat().st_size, None
    for home in HOMES:
        base = repo / home
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            try:
                if p.is_file() and not p.is_symlink() and p.stat().st_size == size:
                    want = want or sha(src)
                    if sha(p) == want:
                        return p
            except OSError:
                continue
    return None


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def to_trash(p: Path, verified_note: str = "") -> None:
    """Move p to the OS Trash using an available tool; never delete permanently."""
    mac_trash = Path("/usr/bin/trash")
    if mac_trash.is_file():
        subprocess.run([str(mac_trash), str(p)], check=True)
        return
    trash_cmd = shutil.which("trash")
    if trash_cmd:
        subprocess.run([trash_cmd, str(p)], check=True)
        return
    gio_cmd = shutil.which("gio")
    if gio_cmd:
        subprocess.run([gio_cmd, "trash", str(p)], check=True)
        return
    try:
        from send2trash import send2trash  # type: ignore
        send2trash(str(p))
        return
    except Exception:
        pass
    detail = f" ({verified_note})" if verified_note else ""
    raise SystemExit(
        f"file_inbox: no Trash command is installed on this system{detail}. "
        f"The original was left untouched at {p}; you can remove it yourself."
    )


def take(src: Path, dest: str | None, repo: Path = REPO, trash=None) -> str:
    if not src.is_file():
        raise SystemExit(f"file_inbox: not a file: {src}")
    if SECRET.search(src.name):
        raise SystemExit(f"file_inbox: {src.name} looks like a secret; it never goes into the repo. Ask the user.")
    if _is_within(src.resolve(), repo.resolve()):
        raise SystemExit(f"file_inbox: {src} is already inside this repo. To give it another home, use git mv or mv.")
    home = twin(src, repo)
    if home:
        rel_home = home.relative_to(repo)
        if trash is not None:
            trash(src)
        else:
            to_trash(src, f"already in the repo at {rel_home}")
        return f"already in the repo at {rel_home} (same bytes); {src.name} is in the Trash"
    if not dest:
        raise SystemExit("file_inbox: no copy in the repo yet; give its home as DEST (STRUCTURE.md)")
    d = (repo / dest).resolve()
    if not _is_within(d, repo.resolve()):
        raise SystemExit("file_inbox: DEST must be inside this repo")
    if d.is_dir() or dest.endswith("/"):
        d = d / src.name
    if d.exists():
        raise SystemExit(f"file_inbox: {d} already exists with other content; pick another name")
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, d)
    if sha(d) != sha(src):
        raise SystemExit("file_inbox: the copy differs from the original; the original was not touched")
    rel_dest = d.relative_to(repo.resolve())
    if trash is not None:
        trash(src)
    else:
        to_trash(src, f"verified copy saved at {rel_dest}")
    return f"moved to {rel_dest}; the original is in the Trash"


def scan(roots=None, days: int = 14) -> list[Path]:
    out: list[Path] = []
    cut = time.time() - days * 86400
    for root in roots or LOOSE:
        try:
            out += [
                p for p in sorted(root.iterdir())
                if p.is_file() and JOB_NAME.search(p.name)
                and not SECRET.search(p.name) and p.stat().st_mtime >= cut
            ]
        except OSError:
            continue
    return out


def selftest() -> int:
    import os
    bad: list[str] = []

    def ok(name: str, cond: bool) -> None:
        print(f"  [{'ok ' if cond else 'FAIL'}] {name}")
        if not cond:
            bad.append(name)

    with tempfile.TemporaryDirectory() as td:
        t = Path(td).resolve()
        dl, repo, bin_ = t / "Downloads", t / "repo", t / "bin"
        for d in (dl, repo / "applications" / "northwind-warehouse" / "sources", bin_):
            d.mkdir(parents=True)
        a = dl / "jd_warehouse_lead (1).pdf"
        b = dl / "jd_warehouse_lead.pdf"
        a.write_bytes(b"warehouse-jd")
        b.write_bytes(b"warehouse-jd")
        old_file = dl / "resume_old.pdf"
        old_file.write_bytes(b"old-resume")
        old_ts = time.time() - 30 * 86400
        os.utime(old_file, (old_ts, old_ts))
        unrelated = dl / "grocery_list.txt"
        unrelated.write_text("milk, eggs\n", encoding="utf-8")

        def trash(p: Path) -> None:
            shutil.move(str(p), bin_ / p.name)

        both = f"'{a}' '{b}'\n\nplease file these"
        ok("quoted paths are both found", named_files(both, [dl]) == [a, b])
        ok("a bare path with spaces is found", named_files(f"see {b} please", [dl]) == [b])
        ok("a backslash-escaped path is found",
           named_files(re.sub(r"([ ()])", r"\\\1", str(b)), [dl]) == [b])
        ok("a message naming no file gives nothing", not stop_findings("check my Downloads", "", [dl]))
        ok("stop_findings warns while a named file is still loose",
           len(stop_findings(both, "Filed.", [dl])) == 1)
        ok("the 'Left in place' line clears stop_findings",
           not stop_findings(both, "Done.\nLeft in place: user still reviewing it", [dl]))
        ok("scan lists recent job files only (skips old and unrelated)",
           scan([dl]) == sorted([a, b]))

        secret = dl / "personal_key.txt"
        secret.write_text("secret-value", encoding="utf-8")
        try:
            take(secret, "applications/northwind-warehouse/", repo, trash)
            refused = False
        except SystemExit:
            refused = True
        ok("a secret is refused and stays put", refused and secret.exists())
        ok("scan skips secrets", secret not in scan([dl]))

        take(a, "applications/northwind-warehouse/sources/jd.pdf", repo, trash)
        saved_jd = repo / "applications" / "northwind-warehouse" / "sources" / "jd.pdf"
        ok("take moves: home has it, original is trashed",
           saved_jd.read_bytes() == b"warehouse-jd" and not a.exists() and (bin_ / a.name).exists())
        ok("a duplicate second copy is only trashed",
           "already in the repo" in take(b, None, repo, trash) and not b.exists())
        ok("stop_findings passes once both are gone", not stop_findings(both, "Filed.", [dl]))

        other = dl / "jd_other.pdf"
        other.write_bytes(b"different-content")
        try:
            take(other, "applications/northwind-warehouse/sources/jd.pdf", repo, trash)
            refused = False
        except SystemExit:
            refused = True
        ok("an existing different file is never overwritten", refused and other.exists())

        try:
            take(other, "../outside.pdf", repo, trash)
            refused = False
        except SystemExit:
            refused = True
        ok("DEST outside the repo is refused", refused and other.exists())

    print("file_inbox selftest " + ("FAILED: " + "; ".join(bad) if bad else "OK"))
    return 1 if bad else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--selftest"]:
        sys.exit(selftest())
    if args and args[0] == "take" and len(args) in (2, 3):
        print(take(Path(args[1]).expanduser(), args[2] if len(args) == 3 else None))
        sys.exit(0)
    if args == ["scan"]:
        found = scan()
        print("\n".join(str(p) for p in found) or "nothing loose")
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
