#!/usr/bin/env python3
"""forward_only.py: new non-truth rules apply to dossiers built on or after their start date.

A dossier's build date is the day its first file was committed (`git log --diff-filter=A`); a
dossier with no commit yet is treated as built today (in your configured local zone via
scripts/config.py `local_now()` when available). A gate listed in GATE_SINCE skips a dossier built
before that gate's date. Truth rules (work-authorization answers, retired facts, titles and dates,
anything false that could reach an employer) are never listed here: they apply to every dossier.

Usage:
  python3 scripts/forward_only.py <applications/slug>   # build date and gate exemptions
  python3 scripts/forward_only.py --selftest
"""
from __future__ import annotations

import subprocess
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

if __name__ == "__main__" and "--selftest" in sys.argv:
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

# Non-truth structural gates and the day each began. Dossiers built earlier are exempt so
# upgrading does not fail older records. Truth gates are never added to this table.
GATE_SINCE: dict[str, tuple[str, str]] = {
    "tailoring-trace": ("2026-12-25", "changed-lines tailoring trace in resume_gate.py"),
    "jd-map": ("2026-12-25", "verify_claims.py R16 JD map shape"),
    "typed-on-record": ("2026-12-25", "fill_ready.py handover: typed text word for word from the dossier"),
    "page-format": ("2026-12-25", "resume_gate.py optional page-format rules"),
}


def _today_iso() -> str:
    try:
        import config  # type: ignore
        return config.local_now().date().isoformat()
    except Exception:
        return date.today().isoformat()


def dossier_of(path: Path | str) -> Path | None:
    """The dossier folder a file sits in (applications/<slug>/...), or None for anything else."""
    parts = Path(path).resolve().parts
    return Path(*parts[:parts.index("applications") + 2]) if "applications" in parts[:-2] else None


_BUILT: dict[str, str] | None = None


def _build_dates() -> dict[str, str]:
    """{dossier folder name: first commit date} for committed dossiers, from one git call (cached)."""
    global _BUILT
    if _BUILT is None:
        _BUILT = {}
        try:
            out = subprocess.run(
                ["git", "-c", "core.quotepath=off", "log", "--diff-filter=A", "--format=@%as", "--name-only", "--", "applications/"],
                cwd=REPO, capture_output=True, text=True, timeout=60,
            ).stdout
            day = ""
            for ln in out.split("\n"):  # newest first, so the last date seen per folder is earliest
                if ln.startswith("@"):
                    day = ln[1:]
                elif ln.startswith("applications/") and ln.count("/") >= 2:
                    _BUILT[ln.split("/")[1]] = day
        except Exception:
            pass
    return _BUILT


def built_on(dossier: Path | str) -> str:
    """The dossier's build date (YYYY-MM-DD); today when nothing in it is committed yet."""
    return _build_dates().get(Path(dossier).name) or _today_iso()


def exempt(dossier: Path | str, gate: str) -> str:
    """Why `gate` skips this dossier ('' = it applies): built before the gate began."""
    since, note = GATE_SINCE[gate]
    built = built_on(dossier)
    return f"built {built}, before {gate} began {since} ({note}; forward-only)" if built < since else ""


def selftest() -> int:
    global _BUILT
    saved, ok = _BUILT, True
    try:
        _BUILT = {"old-nurse": "2026-12-20", "mid-acct": "2026-12-25", "new-trades": "2027-01-05"}
        # Temporarily split one gate date to verify mixed-cutoff behavior too.
        saved_gates = dict(GATE_SINCE)
        GATE_SINCE["tailoring-trace"] = ("2026-12-30", "split test")
        try:
            cases = [
                ("a dossier built before a gate began is exempt",
                 bool(exempt("applications/old-nurse", "jd-map"))),
                ("a dossier built on the start date is not exempt",
                 not exempt("applications/mid-acct", "jd-map")),
                ("a dossier built after a gate began is not exempt",
                 not exempt("applications/new-trades", "tailoring-trace")),
                ("between two gates: exempt from the later one, not from the earlier one",
                 bool(exempt("x/mid-acct", "tailoring-trace")) and not exempt("x/mid-acct", "jd-map")),
                ("an uncommitted dossier is built today, so no gate skips it",
                 not exempt("applications/brand-new", "jd-map")
                 if _today_iso() >= GATE_SINCE["jd-map"][0]
                 else bool(exempt("applications/brand-new", "jd-map"))),
                ("no truth gate is listed",
                 not any(k in GATE_SINCE for k in ("canon", "visa", "verify_claims", "R9"))),
                ("a dossier file maps to its dossier, the master to none",
                 str(dossier_of(REPO / "applications/old-nurse/resume/x.pdf")).endswith("applications/old-nurse")
                 and dossier_of(REPO / "resume/resume.html") is None),
            ]
        finally:
            GATE_SINCE.clear()
            GATE_SINCE.update(saved_gates)
        cases.append(("all shipped gates start on 2026-12-25",
                      all(v[0] == "2026-12-25" for v in GATE_SINCE.values())))
        for name, good in cases:
            print(("  ok   " if good else "  FAIL ") + name)
            ok &= good
    finally:
        _BUILT = saved
    print("forward_only selftest: " + ("OK" if ok else "FAILED"))
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    if len(argv) < 2:
        print(__doc__)
        return 2
    d = Path(argv[1].rstrip("/"))
    print(f"{d.name}: built {built_on(d)}")
    for g in GATE_SINCE:
        print(f"  {g}: {exempt(d, g) or 'applies'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
