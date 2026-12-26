#!/usr/bin/env python3
"""commit_guard.py: commit-time checks (warning-only) and autostash refusal.

WHY THIS EXISTS
The Stop gate (scripts/hooks.py --stop) only sees files still uncommitted when a turn ends, so a chat
that writes a record or outbound dossier copy and commits it in the same turn never meets it. A git
pre-commit hook is the one door every commit passes, whoever makes it: a chat, Codex or you in a
terminal. At commit time, every check here prints warnings and lets the commit through (exit 0).
The agent-side check refuses autostash commands that can sweep up uncommitted work from another open
chat.

MODES
    commit_guard.py --pre-commit   git pre-commit hook: warns (exit 0) on record defects, new
                                   verify_claims findings in staged outbound copy (comparing index
                                   against HEAD, loading verify_claims and canon from HEAD), and
                                   failing --selftest runs on staged scripts/*.py
    commit_guard.py --pre-tool     PreToolUse hook (JSON on stdin): exit 2 refuses autostash commands
    commit_guard.py --install      sets the repo-local git hook config (safe to repeat; SessionStart runs it)
    commit_guard.py --selftest     proves both guards work, on synthetic data in a temp folder

FAILS OPEN. A missing script, a gate that crashes, no git, or a git too old for config-based hooks
never stops a commit or a session.
"""
from __future__ import annotations

import collections
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

if __name__ == "__main__" and "--selftest" in sys.argv:
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

REPO = Path(__file__).resolve().parents[1]
HOOK_NAME = "job-commit-guard"
GIT = "git"

# git runs a hook from the top of the working tree. Written so a checkout without this script, or a
# machine without python3, skips the hook instead of failing every commit.
HOOK_CMD = ('if [ -f scripts/commit_guard.py ] && command -v python3 >/dev/null 2>&1; '
            'then python3 scripts/commit_guard.py --pre-commit; fi')

TRACKER = "pipeline/tracker.html"
TRUTHY = {"", "true", "1", "yes", "on"}
AUTOSTASH_KEYS = {"rebase.autostash", "pull.autostash", "merge.autostash"}
HOOK_KEY_PREFIX = f"hook.{HOOK_NAME}"

WHY_AUTOSTASH = ("--autostash is refused here. It stashes every uncommitted change in this folder, including work "
                 "from another open chat, and a failed re-apply can leave the repo stuck mid-rebase. Commit your own "
                 "files, then run `git pull --rebase`. If someone else's uncommitted files block that, run "
                 "`git pull --no-rebase`.")
WHY_AUTOSTASH_ON = ("Turning autostash on is refused here, for the same reason as --autostash: it can sweep up work "
                    "from another open chat. Commit your own files first, then pull.")

# Wrappers that may sit in front of the real command word.
_PREFIX_WORDS = {"sudo", "env", "command", "exec", "time", "nohup", "nice"}
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_GLOBAL_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
_CONFIG_READ_FLAGS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l"}
_CONFIG_UNSET_FLAGS = {"--unset", "--unset-all", "--remove-section", "--rename-section"}
_CONFIG_WITH_VALUE = {"--file", "-f", "--blob", "--type", "--default", "--comment", "--value"}
_CONFIG_VERBS = {"get", "list", "set", "unset", "rename-section", "remove-section", "edit"}

# Staged outbound dossier copy checked by verify_claims at commit time.
OUTBOUND_FILES = re.compile(
    r"^applications/([^/]+)/(?:application\.md|referrals\.md|interview-prep\.md|cover-letter/[^/]+\.(?:html|md|pdf)"
    r"|resume/[^/]+\.html|calls/.+\.md|[^/]*deck[^/]*/.+\.(?:html|md)|correspondence/.+\.md)$", re.I)

# Only text/PDF files are materialized from git so large image assets stay out of commit checks.
_CLAIM_TEXT = re.compile(r"\.(?:md|html?|pdf|txt)$", re.I)

# Gate modules loaded from HEAD so another chat's half-edited working copy cannot skew commit checks.
_GATE_MODULES = ("verify_claims", "canon", "voice_check", "batch_voice_check")

# Staged scripts/*.py that accept --selftest.
SCRIPT_FILE = re.compile(r"^scripts/[^/]+\.py$")
_ACCEPTS_SELFTEST = re.compile(r"""add_argument\(\s*["']--selftest["']|==\s*["']--selftest["']"""
                               r"""|["']--selftest["']\s*\]|["']--selftest["']\s*(?:in\b|:)""")
SELFTEST_TIMEOUT_S = 180
SELFTEST_WORKERS = 4


def _strip_text(command: str) -> str:
    """Text is not a command: drop here-doc bodies and quoted strings holding a space (commit messages,
    echoed notes), so writing ABOUT these flags is allowed. A quoted single token ("--flag") stays."""
    cmd = re.sub(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", " ", command, flags=re.S | re.M)
    cmd = re.sub(r"'[^'\n]*\s[^'\n]*'|\"[^\"\n]*\s[^\"\n]*\"", " ", cmd)
    cmd = cmd.replace("\\\n", " ")
    return cmd.replace('"', " ").replace("'", " ")


def _git_calls(command: str) -> list[tuple[list[str], list[str]]]:
    """Each git call in a shell command, as (the -c config values, the subcommand and its arguments)."""
    calls = []
    for seg in re.split(r"[;&|\n()`]", _strip_text(command)):
        toks = seg.split()
        i = 0
        while i < len(toks) and (toks[i] in _PREFIX_WORDS or _ENV_ASSIGN.match(toks[i])):
            i += 1
        if i >= len(toks) or not (toks[i] == "git" or toks[i].endswith("/git")):
            continue
        i += 1
        configs: list[str] = []
        while i < len(toks) and toks[i].startswith("-"):
            tok = toks[i]
            if tok in _GLOBAL_WITH_VALUE:
                if tok == "-c" and i + 1 < len(toks):
                    configs.append(toks[i + 1])
                i += 2
            else:
                i += 1
        calls.append((configs, toks[i:]))
    return calls


def _config_danger(args: list[str]) -> str | None:
    flags = {a for a in args if a.startswith("-")}
    positional: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok in _CONFIG_WITH_VALUE:
            i += 1
        elif not tok.startswith("-"):
            positional.append(tok)
    verb = positional.pop(0) if positional and positional[0] in _CONFIG_VERBS else ""
    if flags & _CONFIG_READ_FLAGS or verb in {"get", "list"} or not positional:
        return None
    key = positional[0].lower()
    value = positional[1].lower() if len(positional) > 1 else None
    unsetting = bool(flags & _CONFIG_UNSET_FLAGS) or verb in {"unset", "remove-section", "rename-section"}
    if unsetting:
        return None
    if key in AUTOSTASH_KEYS and value is not None and value in TRUTHY:
        return WHY_AUTOSTASH_ON
    return None


def danger(command: str) -> str | None:
    """The reason a shell command is refused, or None."""
    for configs, argv in _git_calls(command):
        for item in configs:
            key, _, value = item.partition("=")
            if key.lower() in AUTOSTASH_KEYS and value.lower() in TRUTHY:
                return WHY_AUTOSTASH_ON
        if not argv:
            continue
        sub, args = argv[0], argv[1:]
        if sub in {"pull", "rebase", "merge"}:
            if any(len(a) >= 7 and "--autostash".startswith(a) for a in args):
                return WHY_AUTOSTASH
        elif sub == "config":
            why = _config_danger(args)
            if why:
                return why
    return None


def _git(repo: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([GIT, *args], cwd=repo, input=stdin, capture_output=True)


def run(args: list[str], repo: Path) -> tuple[int, str]:
    """Run a gate script from the repo root. -1 means it could not run at all."""
    try:
        p = subprocess.run([sys.executable, *args], cwd=repo, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return -1, f"{type(e).__name__}: {e}"
    return p.returncode, (p.stdout + p.stderr).strip()


def staged(repo: Path) -> list[str]:
    try:
        p = subprocess.run([GIT, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], cwd=repo,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return [x for x in p.stdout.split("\0") if x] if p.returncode == 0 else []


def _record_patterns():
    """hooks.py owns which files are records and which dossiers are scaffolding."""
    try:
        import hooks
        return hooks.RECORD_FILE, hooks._SCAFFOLD
    except Exception:
        return None, None


def gates_for(paths: list[str]) -> list[list[str]]:
    """The gates a set of staged paths needs. Scoped to those paths, so an old row in a file you did
    not stage never stops today's commit."""
    records, scaffold = _record_patterns()
    if records is None:
        return []
    real = [p for p in paths if not scaffold.match(p)]
    gates = []
    if TRACKER in real:
        gates.append(["scripts/tracker_check.py"])
    recs = [p for p in real if records.search(p)]
    if recs:
        gates.append(["scripts/records_check.py", "--files", *recs])
    return gates


def _is_finding(gate: str, rc: int, out: str) -> bool:
    """Only a real finding warns. tracker_check says BROKEN (exit 2); records_check exits 1.
    A 'not checked' exit, a crash or a timeout is reported and lets the commit through."""
    if gate.endswith("tracker_check.py"):
        return rc != 0 and "BROKEN" in out
    return rc == 1


def _what_to_fix(gate: list[str], out: str) -> str:
    if gate[0].endswith("tracker_check.py"):
        return ("pipeline/tracker.html has a script error, so the tracker page would open blank. Usually it is a "
                "stray double quote inside a row; write it as \\\" instead.\n"
                f"{out[-800:]}\n"
                "Check it again with: python3 scripts/tracker_check.py")
    files = " ".join(gate[2:])
    return ("A record row is not in the shape the job-search scripts read, so they would miss it. Each row below "
            "names the problem. The shapes are in .claude/rules/records-format.md.\n"
            f"{out[-1500:]}\n"
            f"Check it again with: python3 scripts/records_check.py --files {files}")


def _materialize(repo: Path, dossier: str, dest: Path, from_index: bool) -> bool:
    """Write one dossier's text files as git holds them (HEAD, or the index being committed) under dest/."""
    rel = f"applications/{dossier}"
    listing = (_git(repo, "ls-files", "-z", "--", rel) if from_index
               else _git(repo, "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", rel)).stdout
    names = [n for n in listing.decode("utf-8", "surrogateescape").split("\0")
             if n and _CLAIM_TEXT.search(n) and "/node_modules/" not in n]
    if not names:
        return False
    spec = (":" if from_index else "HEAD:")
    p = _git(repo, "cat-file", "--batch", stdin="".join(f"{spec}{n}\n" for n in names).encode("utf-8", "surrogateescape"))
    if p.returncode != 0:
        return False
    buf, i = p.stdout, 0
    for n in names:
        head_end = buf.index(b"\n", i)
        parts = buf[i:head_end].split()
        i = head_end + 1
        if len(parts) < 3 or parts[1] != b"blob":
            continue
        size = int(parts[2])
        out = dest / n
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(buf[i:i + size])
        i += size + 1
    return True


def _finding_file(where: str) -> str:
    return where.split(" \u00b7 ")[0].split(":")[0].strip()


def _finding_key(f) -> tuple[str, str, str]:
    """What makes two findings the same defect: the rule, the FILE, and the offending text.

    Heading numbers or status suffixes in `where` can shift without creating a new defect.
    """
    return (f.rule, _finding_file(f.where), f.evidence or f.detail)


@contextlib.contextmanager
def _head_gate_modules(td: Path, repo: Path = REPO):
    """Yield verify_claims as repo's HEAD has it, so a half-edited working copy cannot skew the check.
    Raises when that cannot be done; the caller then says the check was skipped."""
    root = td / "gate"
    root.mkdir()
    p = _git(repo, "archive", "--format=tar", "HEAD", "scripts")
    if p.returncode != 0:
        raise RuntimeError(f"git archive HEAD scripts failed: {p.stderr.decode(errors='replace')[:200].strip()}")
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tf:
        tf.extractall(root, filter="data") if hasattr(tarfile, "data_filter") else tf.extractall(root)
    if not (root / "scripts" / "verify_claims.py").is_file():
        raise RuntimeError("scripts/verify_claims.py is not in HEAD")
    for entry in repo.iterdir():
        if entry.name not in ("scripts", ".git"):
            (root / entry.name).symlink_to(entry, target_is_directory=entry.is_dir())
    saved_mods = {m: sys.modules.pop(m) for m in _GATE_MODULES if m in sys.modules}
    saved_path, saved_flag = list(sys.path), sys.dont_write_bytecode
    sys.path.insert(0, str(root / "scripts"))
    sys.dont_write_bytecode = True
    try:
        import verify_claims  # from HEAD; imported here so a code-only commit pays nothing
        yield verify_claims
    finally:
        sys.path[:] = saved_path
        sys.dont_write_bytecode = saved_flag
        for m in _GATE_MODULES:
            sys.modules.pop(m, None)
        sys.modules.update(saved_mods)


def claim_defects(paths: list[str], repo: Path = REPO, gate_repo: Path = REPO) -> list[str]:
    """New verify_claims findings in the staged outbound files, one line each.

    A finding is new only when its key (`_finding_key`) occurs MORE often in the staged copy than in
    HEAD, so a second copy of a bad line in the same file is caught, not passed as old.
    """
    by_dossier: dict[str, set[str]] = {}
    for p in paths:
        m = OUTBOUND_FILES.match(p)
        if m:
            by_dossier.setdefault(m.group(1), set()).add(p.split("/", 2)[2])
    if not by_dossier:
        return []
    out: list[str] = []
    with tempfile.TemporaryDirectory() as td, _head_gate_modules(Path(td), gate_repo) as verify_claims:
        for dossier, rels in sorted(by_dossier.items()):
            sides = {}
            for side in ("head", "index"):
                root = Path(td) / side / dossier
                found = []
                if _materialize(repo, dossier, root, from_index=side == "index"):
                    with contextlib.redirect_stdout(io.StringIO()):
                        found = verify_claims.check_dossier(root / "applications" / dossier)
                sides[side] = found
                shutil.rmtree(root, ignore_errors=True)

            def spot(f):
                return (f.rule, f.where, f.evidence or f.detail)
            budget = collections.Counter(_finding_key(f) for f in sides["head"])
            exact = collections.Counter(spot(f) for f in sides["head"])
            unmatched = []
            for f in sides["index"]:            # pass 1: the same spot as in HEAD, so the NEW one gets named
                if exact[spot(f)] > 0 and budget[_finding_key(f)] > 0:
                    exact[spot(f)] -= 1
                    budget[_finding_key(f)] -= 1
                else:
                    unmatched.append(f)
            for f in unmatched:                 # pass 2: the same defect under a renumbered heading
                if budget[_finding_key(f)] > 0:
                    budget[_finding_key(f)] -= 1
                elif _finding_file(f.where) in rels:
                    out.append(f"  applications/{dossier}/{f.where} [{f.rule}] {f.detail[:220]}"
                               + (f"\n      > {f.evidence[:160]}" if f.evidence else ""))
    return out


@contextlib.contextmanager
def _index_copy(repo: Path):
    """A throwaway folder holding exactly what is staged, so an unstaged fix never hides a red staged test."""
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run(["git", "checkout-index", "-a", f"--prefix={td}/"], cwd=repo, capture_output=True, timeout=60)
        yield Path(td) if r.returncode == 0 else repo


def selftest_scripts(paths: list[str], repo: Path = REPO) -> list[str]:
    """The staged scripts/*.py whose source accepts --selftest."""
    out = []
    for p in paths:
        if SCRIPT_FILE.match(p):
            try:
                src = (repo / p).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _ACCEPTS_SELFTEST.search(src):
                out.append(p)
    return out


def selftest_defects(paths: list[str], repo: Path = REPO, timeout: float = SELFTEST_TIMEOUT_S) -> list[str]:
    """Run `python3 <script> --selftest` for each staged script that accepts it; one warning per red script.

    GIT_* is dropped from the environment so a selftest building its own temp git repo cannot write
    into this commit's index.
    """
    from concurrent.futures import ThreadPoolExecutor
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def one(p: str) -> str | None:
        try:
            r = subprocess.run([sys.executable, p, "--selftest"], cwd=repo, capture_output=True, text=True,
                               timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return (f"  python3 {p} --selftest: timed out after {timeout:.0f} s, no result. "
                    "Make it finish and re-run it.")
        except Exception as e:
            return f"  python3 {p} --selftest could not run ({type(e).__name__}: {e})"
        if r.returncode != 0:
            tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
            return f"  python3 {p} --selftest (exit {r.returncode})\n{tail}"
        return None

    scripts = selftest_scripts(paths, repo)
    if not scripts:
        return []
    with ThreadPoolExecutor(max_workers=SELFTEST_WORKERS) as ex:
        return [x for x in ex.map(one, scripts) if x]


def pre_commit(repo: Path | None = None) -> int:
    """Warn on staged record defects, new verify_claims findings, and red script selftests. Always exits 0."""
    repo = repo or REPO
    paths = staged(repo)
    warnings: list[str] = []
    notes: list[str] = []
    try:
        claims = claim_defects(paths, repo=repo, gate_repo=repo)
    except Exception as e:
        claims = []
        notes.append(f"commit_guard: verify_claims could not run at commit ({type(e).__name__}: {e}); "
                     "run `python3 scripts/verify_claims.py applications/<dossier>` by hand.")
    if claims:
        warnings.append("verify_claims on staged outbound copy (new findings only):\n"
                        + "\n".join(claims[:12])
                        + (f"\n  ... and {len(claims) - 12} more" if len(claims) > 12 else ""))
    for gate in gates_for(paths):
        if not (repo / gate[0]).is_file():
            continue
        rc, out = run(gate, repo)
        if _is_finding(gate[0], rc, out):
            warnings.append(_what_to_fix(gate, out))
        elif rc not in (0, 3):
            notes.append(f"commit_guard: {gate[0]} could not run (exit {rc}), so it was skipped for this commit.")
    try:
        bad_tests = []
        if any(SCRIPT_FILE.match(p) for p in paths):
            with _index_copy(repo) as staged_tree:
                bad_tests = selftest_defects(paths, repo=staged_tree)
        if bad_tests:
            warnings.append("failing --selftest on staged script(s):\n" + "\n\n".join(bad_tests))
    except Exception as e:
        notes.append(f"commit_guard: staged script selftests could not run ({type(e).__name__}: {e}).")
    for note in notes:
        print(note, file=sys.stderr)
    if warnings:
        print("COMMIT WARNING (not blocking): staged files have findings. Commit proceeds.\n\n"
              + "\n\n".join(warnings)
              + "\n\nFix these when ready, then run the matching check again.", file=sys.stderr)
    return 0


def pre_tool() -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
        if data.get("tool_name") != "Bash":
            return 0
        cmd = (data.get("tool_input") or {}).get("command") or ""
        why = danger(cmd) if isinstance(cmd, str) else None
    except Exception:
        return 0
    if why:
        print(f"COMMIT GUARD: {why}", file=sys.stderr)
        return 2
    return 0


def _git_out(repo: Path, *args) -> tuple[int, str]:
    p = subprocess.run([GIT, *args], cwd=repo, capture_output=True, text=True, timeout=20)
    return p.returncode, p.stdout.strip()


def install(repo: Path | None = None) -> int:
    """Set the repo-local hook config. Always exits 0: a copy with no git, a downloaded ZIP or an old git
    simply goes without the commit-time check, and the same checks still run when a chat ends."""
    repo = repo or REPO
    try:
        rc, _ = _git_out(repo, "rev-parse", "--is-inside-work-tree")
        if rc != 0:
            print("commit_guard: this folder is not a git checkout, so there is no commit check to set up.")
            return 0
        changed = False
        for key, val in ((f"{HOOK_KEY_PREFIX}.event", "pre-commit"), (f"{HOOK_KEY_PREFIX}.command", HOOK_CMD),
                         ("rebase.autoStash", "false"), ("pull.autostash", "false")):
            if _git_out(repo, "config", "--local", "--get", key)[1] != val:
                if _git_out(repo, "config", "--local", key, val)[0] != 0:
                    print(f"commit_guard: could not write the git setting {key}; skipping the commit check.")
                    return 0
                changed = True
        rc, listed = _git_out(repo, "hook", "list", "pre-commit")
        if rc != 0 or HOOK_NAME not in listed:
            print("commit_guard: this version of git cannot run config-based hooks, so records are not checked at "
                  "commit time. Nothing is broken: the same checks still run when a chat ends. Updating git turns "
                  "this on.")
            return 0
    except (OSError, subprocess.SubprocessError) as e:
        print(f"commit_guard: git is not usable here ({type(e).__name__}); skipping the commit check.")
        return 0
    print(f"commit_guard: {'installed' if changed else 'already installed'} (pre-commit hook '{HOOK_NAME}', autostash off)")
    return 0


def _selftest_env() -> dict:
    """A temp repo must ignore the caller's git state and global settings (this can run inside a hook)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    return env


def _selftest_scripts_checks(check) -> None:
    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        (r / "scripts").mkdir()
        (r / "scripts" / "good.py").write_text('import sys\nif sys.argv[1:] == ["--selftest"]:\n    print("OK")\n', encoding="utf-8")
        (r / "scripts" / "bad.py").write_text(
            'import sys\nif "--selftest" in sys.argv:\n    print("\\n".join(f"line {i}" for i in range(30)))\n'
            '    print("  x the shift check")\n    sys.exit(1)\n', encoding="utf-8")
        (r / "scripts" / "slow.py").write_text('import sys, time\nif "--selftest" in sys.argv:\n    time.sleep(5)\n',
                                               encoding="utf-8")
        (r / "scripts" / "docs.py").write_text('"""Run python3 scripts/x.py --selftest by hand."""\nraise SystemExit(3)\n',
                                               encoding="utf-8")
        check("a staged script that only mentions --selftest is not run",
              selftest_scripts(["scripts/docs.py", "scripts/good.py", "ops/x.md"], r) == ["scripts/good.py"])
        check("a staged script with a passing --selftest produces no warning", selftest_defects(["scripts/good.py"], r) == [])
        bad_out = selftest_defects(["scripts/good.py", "scripts/bad.py"], r)
        check("a staged script with a failing --selftest is named with the last 15 lines",
              len(bad_out) == 1 and "scripts/bad.py --selftest (exit 1)" in bad_out[0]
              and "x the shift check" in bad_out[0] and "line 29" in bad_out[0] and "line 15" not in bad_out[0])
        to = selftest_defects(["scripts/slow.py"], r, timeout=1)
        check("a staged script whose --selftest times out is reported as timed out",
              len(to) == 1 and "timed out" in to[0] and "no result" in to[0])
    if shutil.which(GIT):
        with tempfile.TemporaryDirectory() as td:
            r = Path(td)
            env = _selftest_env()
            (r / "scripts").mkdir()
            p = r / "scripts" / "roster.py"
            p.write_text('import sys\nif "--selftest" in sys.argv:\n    sys.exit(1)\n', encoding="utf-8")
            for a in (["init", "-q"], ["add", "scripts/roster.py"]):
                subprocess.run([GIT, *a], cwd=r, env=env, capture_output=True)
            p.write_text('import sys\nif "--selftest" in sys.argv:\n    sys.exit(0)\n', encoding="utf-8")
            with _index_copy(r) as tree:
                check("a red staged script is caught even when the unstaged copy is already fixed",
                      len(selftest_defects(["scripts/roster.py"], tree)) == 1)
    check("staged scripts with --selftest are discovered in this repo",
          selftest_scripts(["scripts/verify_claims.py", "scripts/hooks.py"]) == ["scripts/verify_claims.py", "scripts/hooks.py"])


def _selftest_claims(check) -> None:
    """The claim check at commit: only what the commit adds is named, read with HEAD's own gate."""
    if not shutil.which(GIT) or not (REPO / "scripts" / "verify_claims.py").is_file():
        check("claim check self-test skipped: no git, or no verify_claims.py", True)
        return
    bad = "The way your ward runs handover is exactly how I work."
    note = "applications/northwind-nurse/cover-letter/cover-note.md"
    env = _selftest_env()
    with tempfile.TemporaryDirectory() as td:
        r = Path(td) / "repo"
        shutil.copytree(REPO / "scripts", r / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        f = r / note
        f.parent.mkdir(parents=True)

        def git(*a):
            return subprocess.run([GIT, "-c", "user.name=t", "-c", "user.email=t@example.com",
                                   "-c", "core.hooksPath=/dev/null", *a], cwd=r, env=env, capture_output=True, text=True)

        def staged_text(body):
            f.write_text(f"# Cover note\n\n---\nHi Sam,\n\n{body}\n\nThanks,\nJordan\n---\n", encoding="utf-8")
            git("add", "-A")
            return claim_defects([note], repo=r, gate_repo=r)

        saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("GIT_")}
        try:
            git("init", "-q")
            f.write_text("x\n", encoding="utf-8")
            git("add", "-A")
            try:
                claim_defects([note], repo=r, gate_repo=r)
                raised = False
            except RuntimeError:
                raised = True
            check("claims: a repo with no commit yet cannot be compared, and says so", raised)
            git("commit", "-q", "-m", "start")
            hit = staged_text(bad)
            check("claims: a bad line this commit adds is named with its file",
                  any("cover-note.md" in x and "exactly how I" in x for x in hit))
            git("commit", "-q", "-m", "bad line")
            old = staged_text(bad + "\n\nI worked nights on a 24-bed ward.")
            check("claims: a bad line already in HEAD is not named again", not any("exactly how I" in x for x in old))
            check("claims: files outside a dossier run nothing", claim_defects(["README.md"], repo=r, gate_repo=r) == [])
            (r / "scripts" / "verify_claims.py").write_text("raise SystemExit('half-edited')\n", encoding="utf-8")
            f.write_text(f.read_text(encoding="utf-8").replace("Thanks,", "This ward is a perfect fit.\n\nThanks,"), encoding="utf-8")
            git("add", note)
            check("claims: HEAD's gate names a new line while the working copy of the gate is broken",
                  any("perfect fit" in x for x in claim_defects([note], repo=r, gate_repo=r)))
        finally:
            os.environ.update(saved)


def _selftest_end_to_end(check) -> None:
    if not shutil.which(GIT):
        print("  (git not on PATH: end-to-end commit checks not exercised)")
        return
    env = _selftest_env()
    fake_gate = ("import sys\nprint('  [tracker] row 3: status cell later is not a status')\nsys.exit(%d)\n")
    with tempfile.TemporaryDirectory() as td:
        repo = Path(td) / "repo"
        (repo / "scripts").mkdir(parents=True)
        (repo / "pipeline").mkdir()
        shutil.copy(Path(__file__).resolve(), repo / "scripts" / "commit_guard.py")
        shutil.copy(Path(__file__).resolve().parent / "hooks.py", repo / "scripts" / "hooks.py")
        gate = repo / "scripts" / "records_check.py"
        (repo / "scripts" / "tracker_check.py").write_text("print('tracker JS valid')\n", encoding="utf-8")
        ledger = repo / "pipeline" / "sent-ledger.md"

        def git(*a):
            return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, env=env, timeout=30)

        def guard(flag):
            return subprocess.run([sys.executable, "scripts/commit_guard.py", flag], cwd=repo, capture_output=True,
                                  text=True, env=env, timeout=60)

        git("init", "-q", ".")
        git("config", "--local", "user.name", "Sam Lee")
        git("config", "--local", "user.email", "sam@example.com")
        first, second = guard("--install"), guard("--install")
        check("--install exits 0", first.returncode == 0 and second.returncode == 0)
        if git("hook", "list", "pre-commit").stdout.find(HOOK_NAME) < 0:
            print("  (this git cannot run config-based hooks: end-to-end commit checks not exercised)")
            check("--install says plainly that this git cannot run the hook", "cannot run config-based hooks" in first.stdout)
            return
        check("--install is idempotent", "already installed" in second.stdout)
        check("--install turns autostash off, in this repo only",
              git("config", "--local", "--get", "rebase.autoStash").stdout.strip() == "false")

        def commit(text):
            ledger.write_text(text, encoding="utf-8")
            git("add", "pipeline/sent-ledger.md")
            return git("commit", "-q", "-m", "update ledger")

        gate.write_text(fake_gate % 1, encoding="utf-8")
        warned = commit("one\n")
        check("a staged record with a finding warns and lets the commit through (exit 0)", warned.returncode == 0)
        check("the warning names the problem and the row",
              "COMMIT WARNING (not blocking)" in warned.stderr and "row 3" in warned.stderr)
        check("the warned commit succeeded", git("rev-parse", "-q", "--verify", "HEAD").returncode == 0)
        gate.write_text(fake_gate % 0, encoding="utf-8")
        check("a clean record commits", commit("two\n").returncode == 0)
        gate.write_text(fake_gate % 1, encoding="utf-8")
        (repo / "notes.txt").write_text("code\n", encoding="utf-8")
        git("add", "notes.txt")
        check("a commit with no record file runs no gate", git("commit", "-q", "-m", "add notes").returncode == 0)
        sub = repo / "pipeline"
        p = subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "from a subfolder"], cwd=sub,
                           capture_output=True, text=True, env=env, timeout=30)
        check("a commit from a subfolder still works", p.returncode == 0)
        gate.write_text(fake_gate % 3, encoding="utf-8")
        check("a gate that says not checked (exit 3) never refuses", commit("three\n").returncode == 0)
        gate.write_text(fake_gate % 7, encoding="utf-8")
        crashed = commit("four\n")
        check("a gate that crashes never refuses, and says it was skipped",
              crashed.returncode == 0 and "could not run" in crashed.stderr)
        gate.unlink()
        check("a missing gate script never refuses", commit("five\n").returncode == 0)
        bad_script = repo / "scripts" / "red_probe.py"
        bad_script.write_text('import sys\nif "--selftest" in sys.argv:\n    sys.exit(1)\n', encoding="utf-8")
        git("add", "scripts/red_probe.py")
        red = git("commit", "-q", "-m", "add red script")
        check("a staged script with a red --selftest warns and commits (exit 0)",
              red.returncode == 0 and "COMMIT WARNING (not blocking)" in red.stderr and "red_probe.py" in red.stderr)
        (repo / "scripts" / "commit_guard.py").unlink()
        check("a checkout without this script skips the hook", commit("six\n").returncode == 0)


def selftest() -> int:
    global GIT
    import contextlib
    import io
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {'ok' if cond else 'FAIL'}  {name}")

    print("commit_guard.py selftest")
    flag_a, flag_n = "--auto" + "stash", "--no-" + "verify"
    for label, cmd in (
        ("pull with autostash", "git pull --rebase --autostash origin main"),
        ("quoted and chained", 'cd x && git  pull  "--autostash" --rebase origin main'),
        ("an abbreviated flag", "git pull --autost origin main"),
        ("rebase with autostash", "git rebase --autostash origin/main"),
        ("-c rebase.autoStash=true", "git -c rebase.autoStash=true rebase origin/main"),
        ("git config rebase.autostash true", "git config rebase.autostash true"),
        ("git config --global pull.autostash yes", "git config --global pull.autostash yes"),
        ("the newer git config set form", "git config set rebase.autoStash true"),
        ("the flag after a here-doc", f"cat > a <<EOF\nx\nEOF\ngit pull {flag_a} origin main"),
    ):
        check(f"refuses: {label}", danger(cmd))
    for label, cmd in (
        ("commit --no-verify (allowed under warning-only commit guard)", "git commit --no-verify -m x"),
        ("commit -qn (allowed under warning-only commit guard)", "git commit -qn -m x"),
        ("commit -an (allowed under warning-only commit guard)", "git commit -an"),
        ("git commit -m", 'git commit -m "Add shift notes"'),
        ("commit -am", 'git commit -am "update"'),
        ("commit -q -F file", "git commit -q -F msg.txt"),
        ("an attached message holding the letter n", "git commit -mInitial"),
        ("a message that is the text -n", "git commit -m -n"),
        ("commit --amend --no-edit", "git commit --amend --no-edit"),
        ("commit --dry-run", "git commit --dry-run"),
        ("commit -S with an attached key", "git commit -Sabcn -m x"),
        ("commit with a path after --", "git commit -m x -- -n.txt"),
        ("the usual here-doc commit", f"git commit -m \"$(cat <<'EOF'\nban {flag_n} and {flag_a} -n\nEOF\n)\""),
        ("a message that mentions the flag", f'git commit -q -m "ban git commit {flag_n}"'),
        ("a here-doc that mentions both flags", f"cat > notes.md <<'EOF'\nnever git pull {flag_a}; never git commit {flag_n}\nEOF\ngit status"),
        ("git log naming commit with -n", "git log --grep commit -n 5"),
        ("git show -n", "git show -n 1 HEAD"),
        ("a folder with commit in its name", "git -C commit-notes status -n"),
        ("pull --rebase", "git pull --rebase origin main"),
        ("pull --no-rebase", "git pull --no-rebase origin main"),
        ("pull --no-autostash", "git pull --no-autostash origin main"),
        ("stash list", "git stash list"),
        ("reading the setting", "git config --get core.hooksPath"),
        ("reading it the short way", "git config core.hooksPath"),
        ("turning autostash off", "git config rebase.autostash false"),
        ("git config --list", "git config --list"),
        ("removing the guard yourself", "git config --unset-all hook.job-commit-guard.command"),
        ("pointing git at another hooks folder", "git config core.hooksPath /tmp/none"),
        ("echoing about git", "echo git pull --autostash"),
        ("an ordinary program", "python3 scripts/records_check.py -n"),
    ):
        check(f"allows: {label}", not danger(cmd))

    def tool(payload):
        saved, sys.stdin = sys.stdin, io.StringIO(payload)
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                return pre_tool(), err.getvalue()
        finally:
            sys.stdin = saved

    rc, err = tool(json.dumps({"tool_name": "Bash", "tool_input": {"command": "git pull --autostash origin main"}}))
    check("--pre-tool exits 2 on autostash and says why", rc == 2 and "COMMIT GUARD" in err)
    check("--pre-tool exits 0 on --no-verify",
          tool(json.dumps({"tool_name": "Bash", "tool_input": {"command": "git commit --no-verify -m x"}}))[0] == 0)
    check("--pre-tool exits 0 on a normal commit",
          tool(json.dumps({"tool_name": "Bash", "tool_input": {"command": 'git commit -m "Add notes"'}}))[0] == 0)
    check("--pre-tool ignores other tools",
          tool(json.dumps({"tool_name": "Write", "tool_input": {"command": "git commit -n"}}))[0] == 0)
    check("--pre-tool fails open on bad JSON", tool("not json")[0] == 0)

    g = gates_for([TRACKER])
    check("the tracker staged runs tracker_check and records_check",
          ["scripts/tracker_check.py"] in g and ["scripts/records_check.py", "--files", TRACKER] in g)
    check("the records gate reads only the staged file",
          gates_for(["pipeline/sent-ledger.md"]) == [["scripts/records_check.py", "--files", "pipeline/sent-ledger.md"]])
    check("a dossier's application.md is a record",
          gates_for(["applications/northwind-nurse/application.md"])
          == [["scripts/records_check.py", "--files", "applications/northwind-nurse/application.md"]])
    check("a code-only commit runs no gate", gates_for(["scripts/config.py", "README.md"]) == [])
    check("scaffolding dossiers run no gate", gates_for(["applications/TEMPLATE-company-role/application.md"]) == [])
    check("tracker_check's BROKEN result is a finding", _is_finding("scripts/tracker_check.py", 2, "tracker JS BROKEN"))
    check("no tracker file is not a finding", not _is_finding("scripts/tracker_check.py", 2, "no pipeline/tracker.html"))

    with tempfile.TemporaryDirectory() as td:
        plain = Path(td)
        buf = io.StringIO()
        saved_cfg = {k: os.environ.pop(k, None) for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
        try:
            with contextlib.redirect_stdout(buf):
                rc = install(plain)
        finally:
            for k, v in saved_cfg.items():
                if v is not None:
                    os.environ[k] = v
        if shutil.which(GIT):
            check("--install in a folder that is not a git checkout exits 0 and says so",
                  rc == 0 and "not a git checkout" in buf.getvalue())
        buf = io.StringIO()
        saved_git, GIT = GIT, "no-such-git-binary"
        try:
            with contextlib.redirect_stdout(buf):
                rc = install(plain)
            check("--install with no git on the machine exits 0", rc == 0 and "not usable" in buf.getvalue())
            check("staged() with no git finds nothing, so a commit is never refused", staged(plain) == [])
        finally:
            GIT = saved_git

    check("the hook command skips when python3 is missing", "command -v python3" in HOOK_CMD and "|| " not in HOOK_CMD)
    _selftest_scripts_checks(check)
    _selftest_claims(check)
    _selftest_end_to_end(check)
    print("commit_guard selftest:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else "--selftest"
    return {"--pre-commit": pre_commit, "--pre-tool": pre_tool, "--install": install,
            "--selftest": selftest}.get(mode, selftest)()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
