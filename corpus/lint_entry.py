#!/usr/bin/env python3
"""Knowledge-entry mechanical pre-flight lint (round-70, operability).

Four rounds of the C05 candidate failed on defects a script can see before any
seat is spent: a quoted hex run whose stated byte count is not its length (Q14,
M39/M47), a §Q-map that silently dropped criteria (r69: 8 rows against 15), a
git object id with no resolving commit (Q15, M48), and a header trio that is
missing (Q02). This lint reports exactly those four classes. It is a pre-flight,
not an admission gate: a clean lint never substitutes a Q decision.

Checks (each prints one `LINT_<name>=<n>` count of findings):
  QMAP   every `| Qnn |` criterion row of the QUALITY.md bar has a row in the
         entry's `## §Q-map` table (decision cell non-empty). A draft (new or
         edited since its last commit) is held to the QUALITY.md beside this
         file. A filed entry, whose bytes equal the lane repo's HEAD, is held to
         the QUALITY.md of the commit that last changed it: criteria are
         appended after entries are admitted and bind no earlier entry until it
         is re-gated, which edits it (so Q14 and Q15 below are skipped for an
         entry filed under a bar without them). Only filed entries may keep the headings
         used before `## §Q-map`: `## QUALITY check…`, `## Q01–Qnn …`.
  Q14    on a prose line (outside fences) with exactly one backticked hex run
         `H` of >= 4 hex chars and exactly one `N-byte`/`N bytes` count: an
         ellipsis-terminated H must carry no count; otherwise len(H) must be 2*N.
  Q15    a backticked 7-40 hex token introduced by `commit`, `base`, `tip`,
         `since` or `at` must resolve under `git cat-file -e <h>^{commit}` in the
         lane repo.
  HEADER the first lines carry `source:`, `verified-at:`, `recheck:` and
         `coverage-map:` keys.

Usage (cwd = lane root or --lane):
    python3 -B corpus/lint_entry.py --entry <knowledge.md> [--lane <repo>] [--json]
        prints the bar used (`LINT_BAR=draft` or `LINT_BAR=filed@<commit>`) and
        the four counts; exit 0 iff every count is 0; 1 otherwise; 2 if
        unreadable; 64 on usage.
    python3 -B corpus/lint_entry.py --self-test
        a clean synthetic entry scores 0 on all four; one planted defect per
        class scores exactly that class; a filed entry keeps its bar when a
        criterion is appended and loses it when edited. Exit 0 iff all hold.

Read-only: reads the entry, QUALITY.md beside this file, and runs read-only
git commands (cat-file, log, show) in the lane repo.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMES = ("QMAP", "Q14", "Q15", "HEADER")


def txt(path):
    return Path(path).read_text(encoding="utf-8")


def prose_lines(text):
    fenced = False
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            yield n, line


QMAP_HEADING = r"§Q-map"
FILED_HEADING = r"(?:§Q-map|QUALITY check\b[^\n]*|Q01[-–]Q\d+ [^\n]*)"


def lint_qmap(text, quality, heading=QMAP_HEADING):
    """Every QUALITY criterion needs a row in some `## §Q-map` section whose decision cell
    (the column the table header names `decision`) is non-empty."""
    want = re.findall(r"^\| (Q\d+) \|", quality, re.M)
    have = set()
    for m in re.finditer(rf"^## {heading}[ \t]*$(.*?)(?=^## |\Z)", text, re.M | re.S):
        rows = [l for l in m.group(1).splitlines() if l.startswith("|")]
        if not rows:
            continue
        head = [c.strip().lower() for c in rows[0].strip().strip("|").split("|")]
        col = head.index("decision") if "decision" in head else 1
        for l in rows[1:]:
            cells = [c.strip() for c in l.strip().strip("|").split("|")]
            if len(cells) > col and re.fullmatch(r"Q\d+", cells[0]) and cells[col]:
                have.add(cells[0])
    return [q for q in want if q not in have]


def lint_q14(text):
    """Clause = text between `;` or sentence-final `. `; digest lengths (40, 64, 128) are
    file digests, not byte runs, and odd-length tokens are not byte runs. Hex is read in either
    case; an ellipsis (`…` or `...`) inside or just after the backticks truncates the run. In a
    clause with exactly one run, every count of 32 or fewer bytes must equal len(run)/2, and a
    truncated run carries no count."""
    hits = []
    for n, line in prose_lines(text):
        for clause in re.split(r";|\.\s", line):
            runs = [(h, bool(e1 or e2)) for h, e1, e2 in
                    re.findall(r"`([0-9a-fA-F]{4,})(…|\.\.\.)?`(…|\.\.\.)?", clause)
                    if len(h) % 2 == 0 and len(h) not in (40, 64, 128)]
            counts = [int(c) for c in re.findall(r"(\d+)[- ]bytes?\b", clause) if int(c) <= 32]
            if len(runs) != 1 or not counts:
                continue
            h, ell = runs[0]
            if ell or any(c != len(h) // 2 for c in counts):
                hits.append(n)
    return hits


def lint_q15(text, lane, resolve=None):
    resolve = resolve or (lambda h: subprocess.run(
        ["git", "-C", str(lane), "cat-file", "-e", f"{h}^{{commit}}"], capture_output=True).returncode == 0)
    cite = re.compile(r"(?i:\bcommit|\bbase|\btip|\bsince|\bat)\s+`([0-9a-f]{7,40})`(?!…)")
    return [(n, h) for n, line in prose_lines(text) for h in cite.findall(line) if not resolve(h)]


def lint_header(text):
    head = "\n".join(text.splitlines()[:40])
    return [k for k in ("source:", "verified-at:", "recheck:", "coverage-map:")
            if not re.search(rf"^{re.escape(k)}", head, re.M)]


def filed_bar(path, root, lane):
    """(commit, QUALITY.md text) of the bar a filed entry answers to, or None for a draft: an
    entry outside `root`, unknown to the lane repo's HEAD, or differing from it."""
    def git(*args):
        r = subprocess.run(["git", "-C", str(lane), *args], capture_output=True)
        return r.stdout if r.returncode == 0 else None

    try:
        name = Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None
    if git("show", f"HEAD:{name}") != Path(path).read_bytes():
        return None
    commit = (git("log", "-1", "--format=%H", "HEAD", "--", name) or b"").decode().strip()
    if not commit:
        return None
    quality = git("show", f"{commit}:corpus/QUALITY.md")
    # an entry older than QUALITY.md was never gated: it stays on the current bar
    return (commit, quality.decode("utf-8", "ignore")) if quality else None


def lint(path, lane, quality, resolve=None, filed=False):
    text = Path(path).read_text(encoding="utf-8", errors="ignore")
    got = {"QMAP": lint_qmap(text, quality, FILED_HEADING if filed else QMAP_HEADING),
           "Q14": lint_q14(text), "Q15": lint_q15(text, lane, resolve), "HEADER": lint_header(text)}
    if filed:  # a criterion appended after filing binds neither the Q-map nor its own check
        for q in ("Q14", "Q15"):
            if not re.search(rf"^\| {q} \|", quality, re.M):
                got[q] = []
    return got


CLEAN = """source: S001 — x
verified-at: 2026-10-25
recheck: `cmd`
coverage-map: C05
admission-status: candidate

# T

The payload begins `4d616e69666573742d` — ASCII `Manifest-` (9 bytes) at commit `aaaaaaa`.

## §Q-map

| criterion | decision | basis |
|---|---|---|
| Q01 | pass | x |
| Q02 | n/a | y |
"""


def self_test():
    quality = "| id |\n|---|\n| Q01 | a |\n| Q02 | b |\n"
    good = lambda h: h == "aaaaaaa"  # noqa: E731
    with tempfile.TemporaryDirectory(prefix="rev-r70-lint-") as d:
        d = Path(d)
        muts = {
            "clean": (CLEAN, None),
            "QMAP": (CLEAN.replace("| Q02 | n/a | y |\n", ""), "QMAP"),
            "Q14": (CLEAN.replace("(9 bytes)", "(8 bytes)"), "Q14"),
            "Q15": (CLEAN.replace("`aaaaaaa`", "`bbbbbbb`"), "Q15"),
            "HEADER": (CLEAN.replace("recheck: `cmd`\n", ""), "HEADER"),
        }
        for label, (body, cls) in muts.items():
            p = d / f"{label}.md"
            p.write_text(body, encoding="utf-8")
            got = {k: len(v) for k, v in lint(p, d, quality, good).items()}
            want = {k: (1 if k == cls else 0) for k in NAMES}
            if got != want:
                print(f"SELFTEST FAIL {label}: got {got} want {want}")
                return 1
        trunc = CLEAN.replace("`4d616e69666573742d` — ASCII `Manifest-` (9 bytes)",
                              "`4d616e69666573742d…` (9 bytes)")
        p = d / "trunc.md"
        p.write_text(trunc, encoding="utf-8")
        if len(lint(p, d, quality, good)["Q14"]) != 1:
            print("SELFTEST FAIL an ellipsis-truncated run carrying a count was not flagged")
            return 1
        extra = {
            "two counts in one clause": (CLEAN.replace("(9 bytes)", "(9 bytes), a 16-byte prefix"), "Q14", 1),
            "uppercase run, wrong count": (CLEAN.replace("`4d616e69666573742d`", "`4D616E69666573742D`").replace("(9 bytes)", "(8 bytes)"), "Q14", 1),
            "ellipsis outside the backticks": (CLEAN.replace("`4d616e69666573742d` —", "`4d616e69666573742d`… —"), "Q14", 1),
            "decision column reordered, cells blank": (
                CLEAN.replace("| criterion | decision | basis |", "| criterion | basis | decision |")
                .replace("| Q01 | pass | x |", "| Q01 | x | |").replace("| Q02 | n/a | y |", "| Q02 | y | |"), "QMAP", 2),
            "a duplicate §Q-map section does not hide a missing row": (
                CLEAN.replace("| Q02 | n/a | y |\n", "") + "\n## §Q-map\n\n| criterion | decision | basis |\n|---|---|---|\n| Q01 | pass | x |\n", "QMAP", 1),
        }
        for label, (body, cls, want_n) in extra.items():
            p = d / "extra.md"
            p.write_text(body, encoding="utf-8")
            got = {k: len(v) for k, v in lint(p, d, quality, good).items()}
            if got[cls] != want_n or sum(got.values()) != want_n:
                print(f"SELFTEST FAIL {label}: got {got} want {cls}={want_n}")
                return 1
        # filed bar: the last commit that changed the entry decides which criteria bind it
        repo = d / "repo"
        entry = repo / "corpus/knowledge/e.md"
        entry.parent.mkdir(parents=True)
        bar = repo / "corpus/QUALITY.md"

        def git(*args):
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.test",
                            "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                           check=True, capture_output=True)

        def missing():
            filed = filed_bar(entry, repo, repo)
            got = lint(entry, repo, filed[1] if filed else txt(bar), good, bool(filed))
            return got["QMAP"] + [k for k in ("Q14", "Q15", "HEADER") if got[k]]

        # wrong byte count: a Q14 finding, but only once the bar carries Q14
        old = CLEAN.replace("## §Q-map", "## QUALITY check — decisions, not admission").replace("(9 bytes)", "(8 bytes)")
        entry.write_text(old, encoding="utf-8")
        bar.write_text(quality, encoding="utf-8")
        git("init", "-q")
        steps = [("an uncommitted entry under an old heading", ["Q01", "Q02", "Q14"])]
        got = [missing()]
        git("add", "-A")
        git("commit", "-qm", "file")
        bar.write_text(quality + "| Q14 | c |\n", encoding="utf-8")
        git("commit", "-qam", "append Q14")
        steps.append(("a filed entry after Q14 is appended", []))
        got.append(missing())
        entry.write_text(CLEAN.replace("(9 bytes)", "(8 bytes)") + "\nedited\n", encoding="utf-8")
        steps.append(("a filed entry edited since", ["Q14", "Q14"]))
        got.append(missing())
        git("commit", "-qam", "refile without Q14")
        steps.append(("an entry refiled without the new row", ["Q14", "Q14"]))
        got.append(missing())
        for (label, want), have in zip(steps, got):
            if have != want:
                print(f"SELFTEST FAIL {label}: QMAP {have} want {want}")
                return 1
    print("SELFTEST OK: clean 0; four planted defects each scored exactly their class; truncated-run-with-count, two-count clause, uppercase run, outside-ellipsis, reordered decision column, duplicate Q-map section and filed/draft bar handled")
    return 0


class Parser(argparse.ArgumentParser):
    def error(self, message):  # usage errors use the lane's 64
        self.print_usage(sys.stderr)
        print(f"error: {message}", file=sys.stderr)
        raise SystemExit(64)


def main():
    argv = sys.argv[1:]
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                    allow_abbrev=False)
    parser.add_argument("--entry", type=Path)
    parser.add_argument("--lane", type=Path, default=HERE.parent)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    options = [a.split("=", 1)[0] for a in argv if a.startswith("--")]
    if len(set(options)) != len(options):
        parser.error("repeated option")
    if args.self_test:
        if len(argv) > 1:
            parser.error("--self-test takes no other option")
        return self_test()
    if args.entry is None:
        parser.error("--entry or --self-test is required")
    if not args.entry.is_file() or not (HERE / "QUALITY.md").is_file():
        print("could-not-evaluate: entry or QUALITY.md unreadable")
        return 2
    filed = filed_bar(args.entry, HERE.parent, args.lane)
    bar = f"filed@{filed[0][:12]}" if filed else "draft"
    got = lint(args.entry, args.lane, filed[1] if filed else txt(HERE / "QUALITY.md"),
               filed=bool(filed))
    code = 1 if any(got.values()) else 0
    if args.json:
        print(json.dumps({"entry": str(args.entry), "bar": bar, "findings": got, "exit": code}))
        return code
    print(f"LINT_BAR={bar}")
    for k in NAMES:
        print(f"LINT_{k}={len(got[k])} {got[k] if got[k] else ''}".rstrip())
    return code


if __name__ == "__main__":
    sys.exit(main())
