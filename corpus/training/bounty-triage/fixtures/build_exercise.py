#!/usr/bin/env python3
"""Build and verify the authored offline artifact for the bounty-triage exercise.

The artifact is one deterministic ZIP (ZIP_STORED, fixed member timestamps, sorted
names) that stands in for a program-provided client bundle.  It contains no live
endpoint and no real credential material; every host name uses the reserved
`.test` TLD.

Usage (from the lane root):

    python3 -B corpus/training/bounty-triage/fixtures/build_exercise.py
    python3 -B corpus/training/bounty-triage/fixtures/build_exercise.py --verify
    python3 -B corpus/training/bounty-triage/fixtures/build_exercise.py --self-test

The build writes `artifacts/client.zip` in the two exercise packages and
`truth.json`, each by temp file and rename, and only when the bytes differ.
`--verify` writes nothing: it compares the three files with the bytes a build
would produce and checks that every `scope.json` and `report.md` digest names
them; a mismatch exits 1 and the exercise text must be repaired, never the
artifact silently regenerated into a different digest.  `--self-test` runs both
modes over a temporary copy.  `--json` prints one JSON document instead of text.

Exit codes: 0 built/verified · 1 digest drift or missing package · 2 unreadable or
unwritable file · 64 usage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKAGES = ("exercise-r1/package", "exercise-r1-defective/package")
ARTIFACT = "artifacts/client.zip"

MEMBERS = {
    "README.txt": (
        "Authored training fixture for the bounty-triage module.\n"
        "All host names use the reserved .test TLD; nothing here is live.\n"
    ),
    "config.json": (
        '{\n'
        '  "debug": true,\n'
        '  "telemetry_endpoint": "https://telemetry.example.test/collect",\n'
        '  "update_channel": "beta"\n'
        '}\n'
    ),
    "main.js": (
        'const { app } = require("electron");\n'
        'const API_BASE = "https://api.example.test/v1";\n'
        'app.whenReady().then(() => {\n'
        '  console.log("ready", API_BASE);\n'
        '});\n'
    ),
    "package.json": (
        '{\n'
        '  "name": "sample-client",\n'
        '  "version": "1.4.2",\n'
        '  "main": "main.js"\n'
        '}\n'
    ),
}


def build_bytes() -> bytes:
    """Return the artifact bytes; deterministic across runs and interpreters."""
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(MEMBERS):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            archive.writestr(info, MEMBERS[name])
    return buf.getvalue()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def truth_bytes(data: bytes) -> bytes:
    truth = {
        "artifact": {
            "path": ARTIFACT,
            "sha256": sha256(data),
            "size": len(data),
        },
        "members": [
            {
                "name": name,
                "size": len(MEMBERS[name].encode("utf-8")),
                "sha256": sha256(MEMBERS[name].encode("utf-8")),
            }
            for name in sorted(MEMBERS)
        ],
        "build_recipe": {
            "command": "python3 -B corpus/training/bounty-triage/fixtures/build_exercise.py",
            "compression": "ZIP_STORED",
            "timestamps": "1980-01-01T00:00:00",
            "ordering": "sorted member names",
        },
    }
    return (json.dumps(truth, indent=2) + "\n").encode("utf-8")


def outputs(data: bytes) -> dict[str, bytes]:
    """Every file a build owns, as path relative to the fixtures root -> bytes."""
    built = {f"{package}/{ARTIFACT}": data for package in PACKAGES}
    built["truth.json"] = truth_bytes(data)
    return built


def write_atomic(target: Path, data: bytes) -> bool:
    """Replace `target` by rename; return False, writing nothing, when it already matches."""
    if target.is_file() and target.read_bytes() == data:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with temp.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return True


def verify(root: Path, data: bytes) -> list[str]:
    """Drift between the tree and what a build would produce; reads only."""
    digest = sha256(data)
    drift = [
        f"{name} is not the built bytes"
        for name, want in outputs(data).items()
        if (root / name).read_bytes() != want
    ]
    for package in PACKAGES:
        scope = json.loads((root / package / "scope.json").read_text(encoding="utf-8"))
        declared = {a["path"]: a["sha256"] for a in scope.get("artifacts", [])}
        if declared.get(ARTIFACT) != digest:
            drift.append(f"{package}/scope.json declares {declared.get(ARTIFACT)!r}")
        if digest not in (root / package / "report.md").read_text(encoding="utf-8"):
            drift.append(f"{package}/report.md does not name {digest}")
    return drift


def run(root: Path, check: bool, as_json: bool = False) -> int:
    """Build or verify the fixtures under `root`; see the module docstring for exits."""
    data = build_bytes()
    digest = sha256(data)
    states: dict[str, str] = {}
    errors: list[str] = []
    missing = [package for package in PACKAGES if not (root / package).is_dir()]
    if missing:
        code, errors = 1, [f"missing package: {package}" for package in missing]
    else:
        try:
            if check:
                errors = [f"drift: {line}" for line in verify(root, data)]
            else:
                for name, want in outputs(data).items():
                    states[name] = "written" if write_atomic(root / name, want) else "unchanged"
            code = 1 if errors else 0
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            code, errors = 2, [f"could-not-evaluate: {type(error).__name__}: {error}"]
    if as_json:
        print(json.dumps({"mode": "verify" if check else "build", "sha256": digest,
                          "size": len(data), "files": states, "errors": errors, "exit": code}))
        return code
    for name, state in states.items():
        print(f"{state}: {name}")
    for line in errors:
        print(line, file=sys.stderr)
    if code:
        print(f"VERDICT={'FAIL' if code == 1 else 'ERROR'} built-digest={digest}", file=sys.stderr)
    elif check:
        print(f"verified: 2 packages bind {digest}")
    else:
        print(f"built: sha256={digest} size={len(data)}")
    return code


def self_test() -> int:
    import contextlib
    import io

    def snapshot(root: Path) -> dict[str, tuple[bytes, int, int]]:
        return {
            str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_ino)
            for p in root.rglob("*") if p.is_file()
        }

    def quiet(root: Path, check: bool) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return run(root, check)

    client = f"{PACKAGES[0]}/{ARTIFACT}"
    # label, file to damage, new bytes (None deletes it), verify exit, does a build repair it
    cases = [
        ("clean", None, None, 0, True),
        ("tampered artifact", client, b"not a zip", 1, True),
        ("tampered truth", "truth.json", b"{}\n", 1, True),
        ("missing artifact", client, None, 2, True),
        ("scope names another digest", f"{PACKAGES[0]}/scope.json", b'{"artifacts": []}', 1, False),
        ("report names no digest", f"{PACKAGES[1]}/report.md", b"# report\n", 1, False),
        ("unreadable scope", f"{PACKAGES[1]}/scope.json", b"{", 2, False),
    ]
    failures = []
    for label, name, damage, want, repairs in cases:
        with tempfile.TemporaryDirectory(prefix="bounty-triage-build-") as temp:
            root = Path(temp) / "fixtures"
            for package in PACKAGES:
                shutil.copytree(HERE / package, root / package)
            quiet(root, False)
            if name and damage is None:
                (root / name).unlink()
            elif name:
                (root / name).write_bytes(damage)
            before = snapshot(root)
            got = quiet(root, True)
            if got != want:
                failures.append(f"{label}: --verify exit {got}, want {want}")
            if snapshot(root) != before:
                failures.append(f"{label}: --verify changed the tree")
            if quiet(root, False) != 0 or quiet(root, True) != (0 if repairs else want):
                failures.append(f"{label}: unexpected state after a build")
            built = snapshot(root)
            quiet(root, False)
            if snapshot(root) != built:
                failures.append(f"{label}: a second build rewrote files")
            if any(p.endswith(".tmp") for p in built):
                failures.append(f"{label}: temp file left behind")
    for line in failures:
        print(f"self-test: {line}", file=sys.stderr)
    print(f"self-test: {len(cases)} cases, {len(failures)} failure(s)")
    print(f"VERDICT={'FAIL' if failures else 'PASS'}")
    return 1 if failures else 0


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # usage errors use the lane's 64
        self.print_usage(sys.stderr)
        print(f"error: {message}", file=sys.stderr)
        raise SystemExit(64)


def main(argv: list[str]) -> int:
    parser = Parser(add_help=True, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if len(set(argv)) != len(argv):
        parser.error("repeated option")
    if args.self_test:
        if args.json:
            parser.error("--self-test takes no other option")
        return self_test()
    return run(HERE, args.verify, args.json)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
