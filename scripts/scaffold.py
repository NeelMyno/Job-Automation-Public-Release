#!/usr/bin/env python3
"""Create the empty JD map and résumé tailoring record for a dossier.

Usage:
  python3 scripts/scaffold.py applications/<slug>
  python3 scripts/scaffold.py applications/<slug> --gaps
  python3 scripts/scaffold.py --selftest

The first command creates only missing files. After filling the requirements
table, run with --gaps to add a row for each uncovered GAP. Existing answers
stay in place. The selftest uses temporary dossiers and checks the table shapes
against the gates and stage 4b of /wave.

Exit 0 on success or when no change is needed. Exit 2 on bad usage, a missing
dossier, or a file error.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WAVE = ROOT / ".claude/commands/wave.md"

MAP_TITLE = "# JD map - <Company> · <Role> (from {jd}, {day})"
MAP_LENS = "Product lens: <what they make and the surface this role touches, one line> (company-research.md)"
MAP_HEAD = (
    "| # | Requirement (verbatim JD line) | Type | Evidence (00-facts ID, KB18- item, "
    "work sample path, repo artifact) | Fit | Their word (only where true) | How each surface uses it |"
)
MAP_RULE = "|---|---|---|---|---|---|---|"
MAP_ROUTE = (
    "Route: <how this application goes in (form at <url> / email to <address> / portal note, "
    "and whether the cover note is the email body or an attachment)>."
)
LEAD = "## Lead work, in order, for this company"
DIAL = "## Dial (application-protocol.md §13.2)"
DIAL_ROWS = [
    "- GREEN reframes used: <one line each>",
    "- AMBER for you: | line it would say | what is true | who could check | what happens when they do |",
]
GAP_HEAD = "## Gap closers - you decide (never a claim until done)"
GAP_COLS = (
    "| Req | What is missing | Smallest real work that makes it true | Effort | Days | "
    "What you could truthfully say after |"
)
GAP_RULE = "|---|---|---|---|---|---|"

CARDS_IN = "**Cards IN:**"
CARDS_OUT = "**Cards OUT:**"
TRACE = "## Changed lines"
TRACE_COLS = (
    '| # | Section | Master line (or "new") | Dossier line (exact text as on the résumé) | '
    "JD row (R#) | Source (F- IDs or a repo path) |"
)
TRACE_RULE = "|---|---|---|---|---|---|"


def _stage_template() -> list[str]:
    """Read the map directly from stage 4b when the command supplies it."""
    text = WAVE.read_text(encoding="utf-8")
    stage = re.search(r"(?ms)^### 4b\..*?(?=^### |\Z)", text)
    if not stage:
        return []
    for block in re.findall(r"(?ms)^```[^\n]*\n(.*?)^```[ \t]*$", stage.group()):
        lines = block.splitlines()
        if any(line.startswith("# JD map") for line in lines):
            return lines
    raise ValueError("Stage 4b of /wave has no fenced JD map template.")


def _map_labels(template: list[str]) -> dict[str, str]:
    """Keep the command's exact labels, including a route that spans two lines."""
    labels = {}
    for line in template:
        for prefix in ("# JD map", "Product lens:", "Route:", "## Lead work",
                       "## Dial", "- GREEN", "- AMBER", "## Gap closers"):
            if line.startswith(prefix):
                labels[prefix] = line
        if line.startswith("| # |") and "Requirement" in line:
            labels["requirements"] = line
        if line.startswith("| Req |"):
            labels["gaps"] = line
    if "Route:" in labels:
        route = labels["Route:"]
        pos = template.index(route) + 1
        while pos < len(template) and template[pos].strip() and ">" not in route[-2:]:
            if template[pos].startswith(("#", "|", "- ")):
                break
            route += "\n" + template[pos]
            pos += 1
        labels["Route:"] = route
    return labels


def jd_map_skeleton(dossier: Path, day: str | None = None) -> str:
    if day is None:
        import config
        day = config.local_now().date().isoformat()
    jds = sorted(p.name for p in dossier.glob("jd-*.md") if p.name != "jd-map.md" and p.is_file())
    jd = jds[0] if jds else "jd-<slug>.md"
    labels = _map_labels(_stage_template())
    title = labels.get("# JD map", MAP_TITLE.format(jd=jd, day=day))
    title = title.replace("jd-<slug>.md", jd).replace("YYYY-MM-DD", day)
    return "\n".join([
        title, labels.get("Product lens:", MAP_LENS), "",
        labels.get("requirements", MAP_HEAD), MAP_RULE, "",
        labels.get("Route:", MAP_ROUTE), "",
        labels.get("## Lead work", LEAD), "",
        labels.get("## Dial", DIAL),
        labels.get("- GREEN", DIAL_ROWS[0]), labels.get("- AMBER", DIAL_ROWS[1]), "",
        labels.get("## Gap closers", GAP_HEAD), labels.get("gaps", GAP_COLS), GAP_RULE, "",
    ])


def tailoring_skeleton(dossier: Path) -> str:
    return "\n".join([
        f"# Résumé tailoring - {dossier.name}", "",
        CARDS_IN + " ", CARDS_OUT + " ", "",
        TRACE, TRACE_COLS, TRACE_RULE, "",
    ])


def write_skeletons(dossier: Path, day: str | None = None) -> list[str]:
    messages = []
    for path in (dossier / "jd-map.md", dossier / "resume/tailoring.md"):
        rel = path.relative_to(dossier)
        if path.exists():
            messages.append(f"kept {rel}")
            continue
        body = jd_map_skeleton(dossier, day) if path.name == "jd-map.md" else tailoring_skeleton(dossier)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(body)
        except FileExistsError:
            messages.append(f"kept {rel}")
        else:
            messages.append(f"wrote {rel}")
    return messages


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _plain(cell: str) -> str:
    return re.sub(r"[*_`]", "", cell).strip()


def gap_ids(text: str) -> list[str]:
    """Read the requirements table only. Posting rows describe the employer."""
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            continue
        cols = [_plain(cell).lower() for cell in _cells(line)]
        if not all(any(cell.startswith(key) for cell in cols)
                   for key in ("requirement", "type", "evidence", "fit")):
            continue
        indices = {key: next(i for i, cell in enumerate(cols) if cell.startswith(key))
                   for key in ("type", "fit")}
        id_col = next((i for i, cell in enumerate(cols) if cell.startswith("#")), None)
        gaps = []
        for number, row in enumerate(lines[start + 2:], 1):
            if not row.lstrip().startswith("|"):
                break
            cells = _cells(row)
            cells.extend([""] * (len(cols) - len(cells)))
            kind = _plain(cells[indices["type"]]).casefold()
            fit = _plain(cells[indices["fit"]]).upper()
            if fit == "GAP" and kind != "posting":
                rid = _plain(cells[id_col]) if id_col is not None else str(number)
                if not rid:
                    raise ValueError(f"Give requirement row {number} an ID before running --gaps.")
                gaps.append(rid)
        return list(dict.fromkeys(gaps))
    raise ValueError("No requirements table in jd-map.md.")


def add_gap_rows(dossier: Path) -> list[str]:
    path = dossier / "jd-map.md"
    if not path.is_file():
        raise ValueError("No jd-map.md. Run scaffold.py without --gaps first.")
    original = path.read_bytes()
    text = original.decode("utf-8")
    gaps = gap_ids(text)
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    section = next((i for i, line in enumerate(lines)
                    if re.match(r"^##\s+Gap closers\b", line, re.I)), None)
    end = len(lines)
    if section is not None:
        end = next((i for i in range(section + 1, len(lines))
                    if re.match(r"^#{1,2}\s", lines[i])), len(lines))
    table = [] if section is None else [
        i for i in range(section + 1, end) if lines[i].lstrip().startswith("|")
    ]
    have = {_plain(_cells(lines[i])[0]).casefold() for i in table}
    missing = [rid for rid in gaps if rid.casefold() not in have]
    if not missing:
        return [f"Every GAP has a row ({len(gaps)} GAP rows)."]

    additions = []
    if table:
        at = table[-1] + 1
    else:
        labels = _map_labels(_stage_template())
        at = len(lines) if section is None else section + 1
        if section is None:
            additions.extend(["", labels.get("## Gap closers", GAP_HEAD)])
        additions.extend([labels.get("gaps", GAP_COLS), GAP_RULE])
    additions.extend(f"| {rid} |  |  |  |  |  |" for rid in missing)
    prefix = "".join(lines[:at])
    if prefix and not prefix.endswith(("\n", "\r")):
        prefix += newline
    updated = prefix + newline.join(additions) + newline + "".join(lines[at:])
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        pending = Path(temp.name)
        try:
            temp.write(updated.encode("utf-8"))
            temp.close()
            pending.chmod(path.stat().st_mode & 0o777)
            if path.read_bytes() != original:
                raise ValueError("jd-map.md changed during the check. Run --gaps again.")
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
    return ["Added gap rows for " + ", ".join(missing)]


def selftest() -> int:
    import forward_only
    import resume_gate
    import verify_claims

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        dossier = root / "applications/clinic-nurse"
        dossier.mkdir(parents=True)
        (dossier / "jd-clinic.md").write_text("Check medication orders.\n", encoding="utf-8")
        day = "2027-01-04"
        template = _stage_template()
        if template:
            labels = _map_labels(template)
            required = ("# JD map", "Product lens:", "requirements", "Route:", "## Lead work",
                        "## Dial", "- GREEN", "- AMBER", "## Gap closers", "gaps")
            assert all(key in labels for key in required), "Missing stage 4b map label"
            assert "00-facts ID, KB18- item" in labels["requirements"]
            assert "What you could truthfully say after" in labels["gaps"]
            assert "you decide" in labels["## Gap closers"].lower()
            assert "form at <url> / email to <address> / portal note" in labels["Route:"]
        else:
            print("Stage 4b is missing from /wave. Checking the built-in map shape.")
        assert write_skeletons(dossier, day) == ["wrote jd-map.md", "wrote resume/tailoring.md"]
        jd = dossier / "jd-map.md"
        tailoring = dossier / "resume/tailoring.md"
        empty = jd.read_text(encoding="utf-8")
        if template:
            for label in labels.values():
                expected = label.replace("jd-<slug>.md", "jd-clinic.md").replace("YYYY-MM-DD", day)
                assert expected in empty, expected
        trace = tailoring.read_text(encoding="utf-8")
        assert CARDS_IN in trace and CARDS_OUT in trace
        assert resume_gate.TRACE_HEADING.search(trace)
        assert resume_gate.changed_lines_table(trace) == []
        findings = []
        with patch.object(forward_only, "exempt", return_value=""):
            verify_claims.check_jd_map(dossier, findings, root)
        assert [(f.rule, f.detail) for f in findings] == [
            ("R16", "the requirements table has no rows.")
        ], findings
        findings.clear()
        verify_claims.check_card_rule(dossier, findings)
        assert not findings, findings

        rows = [
            "| R4a | Check medication orders | must | F-EMP-1 | **GAP** | | |",
            "| D8 | Train new staff | preferred | F-EMP-2 | gap | | |",
            "| R9 | Night shift | posting | posting: sources/shift.txt | GAP | | |",
            "| R10 | Record handoffs | must | F-EMP-1 | STRONG | | |",
        ]
        filled = empty.replace(MAP_RULE, MAP_RULE + "\n" + "\n".join(rows))
        filled += "| R4a | Order review | Shadow a shift | | | |\n\n## Notes\nKeep this.\n"
        jd.write_text(filled, encoding="utf-8")
        tailoring.write_text(trace + "Keep this too.\n", encoding="utf-8")
        before = (jd.read_bytes(), tailoring.read_bytes())
        write_skeletons(dossier, day)
        assert before == (jd.read_bytes(), tailoring.read_bytes())
        assert gap_ids(filled) == ["R4a", "D8"]
        add_gap_rows(dossier)
        after = jd.read_bytes()
        assert after.decode().count("| R4a |") == 2
        assert "| D8 |  |  |  |  |  |\n\n## Notes" in after.decode()
        assert after.decode().count("| R9 |") == 1
        add_gap_rows(dossier)
        assert jd.read_bytes() == after

        other = root / "applications/warehouse-coordinator"
        other.mkdir()
        write_skeletons(other, day)
        path = other / "jd-map.md"
        text = path.read_text(encoding="utf-8").split("## Gap closers")[0]
        path.write_text(text.replace(MAP_RULE, MAP_RULE + "\n"
                                    "| R1 | Plan loading bays | preferred | | GAP | | |"),
                        encoding="utf-8")
        add_gap_rows(other)
        assert "| R1 |  |  |  |  |  |" in path.read_text(encoding="utf-8")
    print("scaffold selftest passed")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dossier", nargs="?")
    parser.add_argument("--gaps", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args(argv)
    if args.selftest:
        if args.dossier or args.gaps:
            parser.error("--selftest runs alone")
        return selftest()
    if not args.dossier:
        parser.error("give a dossier under applications/")
    dossier = (ROOT / args.dossier).resolve()
    if dossier.parent != (ROOT / "applications").resolve() or not dossier.is_dir():
        parser.error(f"no such dossier under applications/: {args.dossier}")
    messages = add_gap_rows(dossier) if args.gaps else write_skeletons(dossier)
    print("\n".join(messages))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, AssertionError) as exc:
        print(f"scaffold: {exc}", file=sys.stderr)
        sys.exit(2)
