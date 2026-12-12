"""Blind public CLI tests for verification receipt contract V1–V5."""

import base64
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from verification_fixture_dispatch import read_calls
from verification_fixture_tools import (
    PHASES,
    TAG_WHEELS,
    install_phase_commands,
    prepare_phase_inputs,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(__file__).with_name("verification_fixture_tools.py")


def run(args, cwd, **kwargs):
    """Execute a public command while preserving coverage and diagnostics."""
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False, **kwargs)


def git(root, *args):
    result = run(["git", *args], root)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.fixture
def repository(tmp_path, request):
    root = tmp_path / "repo"
    root.mkdir()
    setup = getattr(request, "param", "complete")
    bin_dir = tmp_path / "bin"
    if setup == "minimal":
        return root, bin_dir
    for name in ("src/simrecon/sample.py", "scripts/sample.py"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"if flag:\n    value = 1\n")
    (root / "scripts/branchless.py").write_bytes(b"value = 1\n")
    if setup == "sources":
        return root, bin_dir
    (root / "candidate.txt").write_bytes(b"candidate\n")
    shutil.copyfile(ROOT / "Makefile", root / "Makefile")
    (root / ".gitignore").write_text("artifacts/\ndist/\ncalls.jsonl\n")
    git(root, "init", "-q")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "Receipt fixture")
    git(root, "add", ".")
    git(root, "commit", "-qm", "fixture candidate")
    bin_dir.mkdir()
    install_phase_commands(bin_dir, hybrid=True)
    return root, bin_dir


def invoke(repository, mode="complete", extra=(), interpreter=None, receipt_path=None):
    root, bin_dir = repository
    env = os.environ.copy()
    env["RECEIPT_FIXTURE_MODE"] = mode
    if bin_dir.is_dir():
        env["RECEIPT_FIXTURE_INPUTS"] = str(prepare_phase_inputs(bin_dir, mode))
    env["PATH"] = str(bin_dir) + os.pathsep + env["PATH"]
    result = run(
        [
            interpreter or sys.executable,
            str(ROOT / "scripts/verify.py"),
            "--make",
            str(bin_dir / "make"),
            "--uv",
            str(bin_dir / "uv"),
            *extra,
        ],
        root,
        env=env,
    )
    path = root / (receipt_path or "artifacts/verification/receipt.json")
    receipt = json.loads(path.read_text()) if path.exists() else None
    return result, receipt


def assert_current_receipt_times(receipt, started, finished):
    """Bind genuine success/failure receipts to their own invocation, in UTC."""
    begin, end = (datetime.fromisoformat(receipt[key]) for key in ("started_at", "finished_at"))
    assert started <= begin <= end <= finished
    stamps = [begin, end]
    for phase in receipt["phases"]:
        phase_begin, phase_end = (
            datetime.fromisoformat(phase[key]) for key in ("started_at", "finished_at")
        )
        assert begin <= phase_begin <= phase_end <= end
        stamps.extend((phase_begin, phase_end))
    for stamp in stamps:
        offset = stamp.utcoffset()
        assert offset is not None and offset.total_seconds() == 0


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def failed(result, receipt):
    assert result.returncode != 0
    assert receipt is not None
    assert receipt["result"] == "failed"
    assert receipt["problems"]


@pytest.mark.parametrize("custom", [False, True])
def test_v1_complete_receipt(repository, custom):
    root, bin_dir = repository
    expected_manifest = {name: digest(root / name) for name in git(root, "ls-files").splitlines()}
    commit = git(root, "rev-parse", "HEAD")
    tree = git(root, "rev-parse", "HEAD^{tree}")
    destination = "artifacts/custom/receipt.json" if custom else None
    started = datetime.now(UTC)
    result, receipt = invoke(
        repository,
        extra=("--receipt", destination) if custom else (),
        receipt_path=destination,
    )
    finished = datetime.now(UTC)
    assert result.returncode == 0, result.stderr
    assert receipt is not None
    assert receipt["schema"] == "org.simrecon.verification"
    assert receipt["version"] == 1
    assert receipt["result"] == "passed"
    assert receipt["problems"] == []
    assert receipt["context"] == dict(contract=None, reviewed_tests=None, integration_base=None)
    assert receipt["inputs"] == {}
    assert_current_receipt_times(receipt, started, finished)
    for state in (receipt["before"], receipt["after"]):
        assert state["commit"] == commit
        assert state["tree"] == tree
        assert state["dirty"] is False
        assert state["manifest"] == expected_manifest
        assert state["untracked"] == []
    assert [phase["name"] for phase in receipt["phases"]] == PHASES
    for phase in receipt["phases"]:
        assert phase["returncode"] == 0
        assert phase["name"] in phase["command"]
        assert f"UV={bin_dir / 'uv'}" in phase["command"]
        log = Path(phase["log"])
        assert not log.is_absolute()
        assert f"controlled phase {phase['name']}" in (root / log).read_text()
        for key in ("started_at", "finished_at"):
            offset = datetime.fromisoformat(phase[key].replace("Z", "+00:00")).utcoffset()
            assert offset is not None
            assert offset.total_seconds() == 0
    for key in ("started_at", "finished_at"):
        offset = datetime.fromisoformat(receipt[key].replace("Z", "+00:00")).utcoffset()
        assert offset is not None
        assert offset.total_seconds() == 0
    metrics = {"statements": {"covered": 2, "total": 2}, "branches": {"covered": 2, "total": 2}}
    coverage = receipt["coverage"]
    assert coverage["files"] == {
        "src/simrecon/sample.py": metrics,
        "scripts/sample.py": metrics,
        "scripts/branchless.py": {
            "statements": {"covered": 1, "total": 1},
            "branches": {"covered": 0, "total": 0},
        },
    }
    assert coverage["packages"] == {
        "simrecon": metrics,
        "scripts": {
            "statements": {"covered": 3, "total": 3},
            "branches": {"covered": 2, "total": 2},
        },
    }
    assert coverage["global"] == {
        "statements": {"covered": 5, "total": 5},
        "branches": {"covered": 4, "total": 4},
    }
    assert coverage["reports"] == {
        "json": "artifacts/coverage/coverage.json",
        "html": "artifacts/coverage/html/index.html",
    }
    wheel = root / "dist/simrecon-1.2.0-py3-none-any.whl"
    assert receipt["artifact"] == {
        "path": str(wheel.relative_to(root)),
        "size_bytes": wheel.stat().st_size,
        "sha256": digest(wheel),
        "version": "1.2.0",
    }
    environment = receipt["environment"]
    assert Path(environment["python"]["executable"]).resolve() == Path(sys.executable).resolve()
    assert environment["python"]["version"]
    assert environment["platform"]
    for name in ("make", "uv", "git"):
        assert environment[name]["executable"]
        assert environment[name]["version"]
    assert set(environment["tools"]) == {"ruff", "pyright", "coverage", "pytest"}
    calls = read_calls(root / "calls.jsonl")
    phase_calls = [call for call in calls if any(arg in PHASES for arg in call)]
    assert [phase["command"] for phase in receipt["phases"]] == [
        [str(bin_dir / "make"), *call] for call in phase_calls
    ]


def test_v1_real_make_check(repository):
    root, bin_dir = repository
    result = run(
        ["/usr/bin/make", "-f", str(ROOT / "Makefile"), "check", f"UV={bin_dir / 'uv'}"], root
    )
    assert result.returncode == 0, result.stderr
    calls = read_calls(root / "calls.jsonl")
    assert calls == [
        ["sync", "--locked", "--all-groups"],
        ["run", "--locked", "--no-sync", "python", "scripts/prepare_imagej_reader.py"],
        ["run", "--locked", "ruff", "check", "src", "devtools/src", "tests", "scripts"],
        ["run", "--locked", "ruff", "format", "--check", "src", "devtools/src", "tests", "scripts"],
        ["run", "--locked", "pyright"],
    ]

    (root / "calls.jsonl").unlink()
    for phase in ("sync", "lint", "format", "types"):
        shared = run(["/usr/bin/make", phase, f"UV={bin_dir / 'uv'}"], root)
        assert shared.returncode == 0, shared.stderr
    shared_calls = read_calls(root / "calls.jsonl")
    assert shared_calls == calls


def test_v2_command_failure(repository):
    root, bin_dir = repository
    started = datetime.now(UTC)
    result, receipt = invoke(repository, "command-failure")
    finished = datetime.now(UTC)
    assert receipt is not None
    failed(result, receipt)
    assert_current_receipt_times(receipt, started, finished)
    assert receipt["schema"] == "org.simrecon.verification" and receipt["version"] == 1
    assert receipt["context"] == dict(contract=None, reviewed_tests=None, integration_base=None)
    assert receipt["inputs"] == {}
    assert result.returncode == 23
    assert [phase["name"] for phase in receipt["phases"]] == PHASES[:3]
    assert receipt["phases"][-1]["returncode"] == 23
    assert "controlled failure diagnostic" in result.stdout + result.stderr
    assert receipt["before"] == receipt["after"]
    # Disposable executables record actual argv independently of the receipt.
    # Version queries do not launch phases and impose no phase-order obligation.
    calls = read_calls(root / "calls.jsonl")
    phase_calls = [call for call in calls if any(arg in PHASES for arg in call)]
    assert [[arg for arg in call if arg in PHASES] for call in phase_calls] == [
        ["sync"],
        ["coverage-clean"],
        ["lint"],
    ]
    assert all(f"UV={bin_dir / 'uv'}" in call for call in phase_calls)
    assert [phase["command"] for phase in receipt["phases"]] == [
        [str(bin_dir / "make"), *call] for call in phase_calls
    ]


@pytest.mark.parametrize(
    "options", ["-k 'not invalid_positive_physical_scalars'", "--lf", "tests/a.py"]
)
def test_full_verification_rejects_inherited_test_selection(repository, monkeypatch, options):
    monkeypatch.setenv("PYTEST_ADDOPTS", options)
    result, receipt = invoke(repository)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert "PYTEST_ADDOPTS" in result.stderr
    assert "PYTEST_ADDOPTS" in " ".join(receipt["problems"])
    assert "tests" not in [phase["name"] for phase in receipt["phases"]]


@pytest.mark.parametrize(
    "field,defect",
    [
        ("coverage", "files-array"),
        ("coverage", "duplicate-files"),
        ("artifact", "blank-record"),
        ("artifact", "corrupt-deflate"),
    ],
)
def test_malformed_evidence_supersedes_passing_receipt(repository, field, defect):
    _, bin_dir = repository
    result, previous = invoke(repository)
    assert previous is not None
    assert result.returncode == 0 and previous["result"] == "passed"
    inputs = prepare_phase_inputs(bin_dir, "complete")
    if field == "coverage":
        path = inputs / "artifacts/coverage/coverage.json"
        report = json.loads(path.read_text())
        if defect == "duplicate-files":
            path.write_text('{"files":[],' + json.dumps(report)[1:])
        else:
            report["files"] = []
            path.write_text(json.dumps(report))
    else:
        wheel = next((inputs / "dist").glob("*.whl"))
        with zipfile.ZipFile(wheel) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        record = "simrecon-1.2.0.dist-info/RECORD"
        if defect == "blank-record":
            members[record] += b"\n"
        with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        if defect == "corrupt-deflate":
            # Reserved DEFLATE block type just after the local header and ASCII filename.
            with zipfile.ZipFile(wheel) as archive:
                offset = archive.getinfo(record).header_offset + 30 + len(record)
            data = bytearray(wheel.read_bytes())
            data[offset] = 0x07
            wheel.write_bytes(data)
            with zipfile.ZipFile(wheel) as archive, pytest.raises(zlib.error):
                archive.read(record)
    result, receipt = invoke(repository)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1 and "Traceback" not in result.stderr
    assert receipt[field] is None
    assert receipt["artifact" if field == "coverage" else "coverage"] is not None


def test_empty_html_supersedes_passing_receipt_and_retains_counts(repository):
    root, bin_dir = repository
    result, previous = invoke(repository)
    assert previous is not None and previous["result"] == "passed" and result.returncode == 0
    command = bin_dir / "make"
    command.rename(bin_dir / "make.original")
    command.write_text(
        '#!/bin/sh\n"$0.original" "$@" || exit $?\n'
        'for arg do if [ "$arg" = coverage-html ]; then '
        ": > artifacts/coverage/html/index.html; fi; done\n"
    )
    command.chmod(0o755)
    result, receipt = invoke(repository)
    assert (root / "artifacts/coverage/html/index.html").read_bytes() == b""
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert receipt["coverage"] == previous["coverage"]
    assert receipt["artifact"] is not None


@pytest.mark.parametrize("stale_phase", ["coverage-json", "coverage-html", "wheel"])
def test_successful_noop_cannot_claim_prior_evidence(repository, stale_phase):
    _, bin_dir = repository
    result, previous = invoke(repository)
    assert previous is not None
    assert result.returncode == 0 and previous["result"] == "passed"
    # Preserve previous outputs, then rerun all producers except the selected one.
    command = bin_dir / "make"
    command.rename(bin_dir / "make.original")
    command.write_text(
        "#!/bin/sh\n"
        f'for arg do case "$arg" in coverage-clean|{stale_phase}) exit 0;; esac; done\n'
        'exec "$0.original" "$@"\n'
    )
    command.chmod(0o755)
    result, receipt = invoke(repository)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert [(p["name"], p["returncode"]) for p in receipt["phases"]] == [
        (name, 0) for name in PHASES
    ]
    assert (receipt["artifact"] is None) == (stale_phase == "wheel")
    assert (receipt["coverage"] is None) == (stale_phase == "coverage-json")


@pytest.mark.parametrize(
    "mode",
    [
        "missing-json",
        "missing-html",
        "missing-owned",
        "excluded-coverage",
        "excluded-list-only",
        "global-exclusion-counter",
        "malformed-coverage",
        "no-native-branches",
        "missing-native-numerator",
        "missing-native-destinations",
        "missing-wheel",
        "multiple-wheels",
        "invalid-wheel",
        "inconsistent-native-destinations",
        "conflicting-metadata",
        "invalid-wheel-format",
        "incomplete-record",
        "invalid-record-self",
        "record-hash-mismatch",
        "record-size-mismatch",
        "weak-wheel-hash",
    ],
)
def test_v3_incomplete_evidence(repository, mode):
    root, bin_dir = repository
    if mode in {"missing-json", "missing-html", "missing-wheel"}:
        env = os.environ.copy()
        env["RECEIPT_FIXTURE_MODE"] = "complete"
        for phase in ("coverage-json", "coverage-html", "wheel"):
            seeded = run([str(bin_dir / "make"), phase], root, env=env)
            assert seeded.returncode == 0, seeded.stderr
        assert (root / "artifacts/coverage/coverage.json").is_file()
        assert (root / "artifacts/coverage/html/index.html").is_file()
        assert (root / "dist/simrecon-1.2.0-py3-none-any.whl").is_file()
    result, receipt = invoke(repository, mode)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1


@pytest.mark.parametrize(
    "mode,line_counts,branch_counts",
    [
        ("partial-coverage", (2, 2, 1), (1, 1)),
        ("partial-statements", (2, 2, 0), (2, 2)),
        ("partial-combined", (1, 1, 1), (1, 1)),
        ("zero-coverage", (0, 0, 0), (0, 0)),
    ],
)
def test_advisory_coverage_preserves_exact_evidence(repository, mode, line_counts, branch_counts):
    result, receipt = invoke(repository, mode)
    assert result.returncode == 0, result.stdout + result.stderr
    assert receipt is not None
    assert receipt["result"] == "passed"
    assert receipt["problems"] == []
    assert [(phase["name"], phase["returncode"]) for phase in receipt["phases"]] == [
        (name, 0) for name in PHASES
    ]
    sample = {
        "statements": {"covered": line_counts[0], "total": 2},
        "branches": {"covered": branch_counts[0], "total": 2},
    }
    scripts = {
        "statements": {"covered": line_counts[1] + line_counts[2], "total": 3},
        "branches": {"covered": branch_counts[1], "total": 2},
    }
    assert receipt["coverage"]["files"] == {
        "src/simrecon/sample.py": sample,
        "scripts/sample.py": sample,
        "scripts/branchless.py": {
            "statements": {"covered": line_counts[2], "total": 1},
            "branches": {"covered": 0, "total": 0},
        },
    }
    assert receipt["coverage"]["packages"] == {"simrecon": sample, "scripts": scripts}
    assert receipt["coverage"]["global"] == {
        "statements": {"covered": sum(line_counts), "total": 5},
        "branches": {"covered": sum(branch_counts), "total": 4},
    }


@pytest.mark.parametrize(
    "mode",
    [
        "statement-count-mismatch",
        "branch-count-mismatch",
        "duplicate-executed-lines",
        "duplicate-missing-branches",
        "overlapping-lines",
        "overlapping-branches",
        "malformed-line-destination",
        "malformed-branch-destination",
        "negative-counter",
        "invalid-partial-counter",
    ],
)
def test_advisory_coverage_still_rejects_invalid_native_evidence(repository, mode):
    result, receipt = invoke(repository, mode)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert [(phase["name"], phase["returncode"]) for phase in receipt["phases"]] == [
        (name, 0) for name in PHASES
    ]


@pytest.mark.parametrize(
    "mode,missing_lines,missing_branches,reported",
    [
        ("partial-counter-overstatement", [1, 2], [[1, 2], [1, -1]], 1),
        ("partial-counter-understatement", [], [[1, -1]], 0),
    ],
)
def test_partial_counter_matches_native_missing_arc_sources(
    repository, mode, missing_lines, missing_branches, reported
):
    result, receipt = invoke(repository, mode)
    root, _ = repository
    report = json.loads((root / "artifacts/coverage/coverage.json").read_text())
    item = report["files"]["src/simrecon/sample.py"]
    assert item["missing_lines"] == missing_lines
    assert item["missing_branches"] == missing_branches
    assert item["summary"]["num_partial_branches"] == reported
    assert reported <= item["summary"]["missing_branches"]
    assert report["totals"]["num_partial_branches"] == sum(
        file["summary"]["num_partial_branches"] for file in report["files"].values()
    )
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert [(phase["name"], phase["returncode"]) for phase in receipt["phases"]] == [
        (name, 0) for name in PHASES
    ]


@pytest.mark.parametrize(
    "mode,missing_line",
    [("executed-branch-missing-source", 1), ("executed-branch-missing-destination", 2)],
)
def test_executed_branch_endpoints_cannot_be_missing_statements(repository, mode, missing_line):
    result, receipt = invoke(repository, mode)
    root, _ = repository
    report = json.loads((root / "artifacts/coverage/coverage.json").read_text())
    item = report["files"]["src/simrecon/sample.py"]
    assert item["executed_lines"] == [3 - missing_line]
    assert item["missing_lines"] == [missing_line]
    assert item["executed_branches"] == [[1, 2], [1, -1]]
    assert item["missing_branches"] == []
    assert item["summary"]["num_partial_branches"] == 0
    for key, value in (
        ("covered_lines", 1),
        ("num_statements", 2),
        ("missing_lines", 1),
        ("covered_branches", 2),
        ("num_branches", 2),
        ("missing_branches", 0),
        ("num_partial_branches", 0),
    ):
        assert item["summary"][key] == value
        assert report["totals"][key] == sum(
            file["summary"][key] for file in report["files"].values()
        )
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert [(phase["name"], phase["returncode"]) for phase in receipt["phases"]] == [
        (name, 0) for name in PHASES
    ]


def test_unmeasured_native_endpoint_remains_permitted(repository):
    result, receipt = invoke(repository, "unmeasured-native-endpoint")
    root, _ = repository
    report = json.loads((root / "artifacts/coverage/coverage.json").read_text())
    item = report["files"]["src/simrecon/sample.py"]
    assert item["executed_branches"] == [[1, 3], [1, -1]]
    assert 3 not in item["executed_lines"] + item["missing_lines"]
    assert result.returncode == 0, result.stdout + result.stderr
    assert receipt is not None
    assert receipt["result"] == "passed"
    assert receipt["problems"] == []
    assert receipt["coverage"]["global"] == {
        "statements": {"covered": 5, "total": 5},
        "branches": {"covered": 4, "total": 4},
    }


@pytest.mark.parametrize("execute_statements", [False, True])
@pytest.mark.parametrize("repository", ["sources"], indirect=True)
def test_project_coverage_commands_allow_advisory_percentages(repository, execute_statements):
    root, _ = repository
    empty = root / "scripts/empty.py"
    empty.touch()
    program = root / "scripts/branchless.py" if execute_statements else empty
    command = [sys.executable, "-m", "coverage"]
    config = f"--rcfile={ROOT / 'pyproject.toml'}"
    for args in (
        ["run", config, str(program)],
        ["json", config],
        ["html", config],
        ["report", config],
    ):
        result = run([*command, *args], root)
        assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads((root / "artifacts/coverage/coverage.json").read_text())
    assert report["meta"]["branch_coverage"] is True
    assert set(report["files"]) == {
        "src/simrecon/sample.py",
        "scripts/sample.py",
        "scripts/branchless.py",
        "scripts/empty.py",
    }
    assert report["totals"]["covered_lines"] == int(execute_statements)
    assert report["totals"]["num_statements"] == 5
    assert report["totals"]["covered_branches"] == 0
    assert report["totals"]["num_branches"] == 4
    assert (root / "artifacts/coverage/html/index.html").is_file()


@pytest.mark.parametrize("mode", ["dirty-start", "tracked-change", "commit-change"])
def test_v4_candidate_changes(repository, mode):
    root, _ = repository
    if mode == "dirty-start":
        (root / "candidate.txt").write_bytes(b"dirty\n")
    before_commit = git(root, "rev-parse", "HEAD")
    before_tree = git(root, "rev-parse", "HEAD^{tree}")
    result, receipt = invoke(repository, mode)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    after_commit = git(root, "rev-parse", "HEAD")
    after_tree = git(root, "rev-parse", "HEAD^{tree}")
    assert receipt["before"]["commit"] == before_commit
    assert receipt["before"]["tree"] == before_tree
    assert receipt["after"]["commit"] == after_commit
    assert receipt["after"]["tree"] == after_tree
    if mode == "commit-change":
        assert after_commit != before_commit
        assert after_tree != before_tree
    if mode == "dirty-start":
        assert receipt["before"]["dirty"] is True
    else:
        assert (
            receipt["before"]["manifest"]["candidate.txt"]
            == hashlib.sha256(b"candidate\n").hexdigest()
        )
        assert (
            receipt["after"]["manifest"]["candidate.txt"]
            == hashlib.sha256(
                b"new commit\n" if mode == "commit-change" else b"changed\n"
            ).hexdigest()
        )


def test_v5_context_and_private_input(repository, tmp_path):
    root, _ = repository
    (root / "unrelated-local.txt").write_bytes(b"unapproved local bytes")
    private = tmp_path / "private-owner-data.bin"
    payload = b"private bytes must never appear in receipt\x00"
    private.write_bytes(payload)
    result, receipt = invoke(
        repository,
        extra=(
            "--contract",
            "VRC-01",
            "--reviewed-tests",
            "review-label",
            "--base",
            "base-label",
            "--input",
            f"approved={private}",
        ),
    )
    assert result.returncode == 0, result.stderr
    assert receipt is not None
    assert receipt["context"] == {
        "contract": "VRC-01",
        "reviewed_tests": "review-label",
        "integration_base": "base-label",
    }
    fingerprint = {"size_bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    for state in (receipt["before"], receipt["after"]):
        assert state["untracked"] == ["unrelated-local.txt"]
        assert "unrelated-local.txt" not in state["manifest"]
    assert "unapproved local bytes" not in json.dumps(receipt)
    assert receipt["inputs"] == {"approved": {"before": fingerprint, "after": fingerprint}}
    assert str(private) not in json.dumps(receipt)
    assert "private bytes" not in json.dumps(receipt)


@pytest.mark.parametrize(
    "kind,repository",
    [
        ("duplicate", "minimal"),
        ("unnamed", "minimal"),
        ("directory", "complete"),
        ("missing", "complete"),
        ("changed", "complete"),
    ],
    indirect=["repository"],
)
def test_v5_invalid_inputs(repository, tmp_path, monkeypatch, kind):
    private = tmp_path / "private-input.bin"
    private.write_bytes(b"original input")
    extra = ["--input", f"approved={private}"]
    if kind == "duplicate":
        extra += ["--input", f"approved={private}"]
    elif kind == "unnamed":
        extra = ["--input", f"={private}"]
    elif kind == "directory":
        extra = ["--input", f"approved={tmp_path}"]
    elif kind == "missing":
        private.unlink()
    monkeypatch.setenv("RECEIPT_PRIVATE_INPUT", str(private))
    result, receipt = invoke(repository, "input-change" if kind == "changed" else "complete", extra)
    if kind in {"duplicate", "unnamed"}:
        assert result.returncode == 2
        assert receipt is None
        assert not (repository[0] / "artifacts").exists()
    assert result.returncode in (1, 2)
    assert "can't open file" not in result.stderr
    if receipt is None:
        assert result.returncode == 2
        assert "error:" in result.stderr
    if receipt is not None:
        assert receipt is not None
        failed(result, receipt)
        assert str(private) not in json.dumps(receipt)
        assert "original input" not in json.dumps(receipt)
    if kind == "changed":
        assert result.returncode == 1
        assert receipt is not None
        failed(result, receipt)
        assert receipt["inputs"]["approved"]["before"] == {
            "size_bytes": 14,
            "sha256": hashlib.sha256(b"original input").hexdigest(),
        }
        assert receipt["inputs"]["approved"]["after"] == {
            "size_bytes": 13,
            "sha256": hashlib.sha256(b"changed input").hexdigest(),
        }


def test_v1_native_system_python_entry(repository):
    result, receipt = invoke(repository, interpreter="/usr/bin/python3")
    assert result.returncode == 0, result.stderr
    assert receipt is not None
    assert receipt["result"] == "passed"
    native_version = run(["/usr/bin/python3", "--version"], repository[0])
    assert native_version.returncode == 0
    assert native_version.stdout.strip().split()[-1] in receipt["environment"]["python"]["version"]


def test_v4_forbidden_tracked_receipt(repository):
    root, _ = repository
    original = (root / "candidate.txt").read_bytes()
    result, _ = invoke(repository, extra=("--receipt", "candidate.txt"))
    assert result.returncode != 0
    assert "can't open file" not in result.stderr
    assert (root / "candidate.txt").read_bytes() == original
    assert git(root, "status", "--porcelain") == ""


@pytest.mark.parametrize("repository", ["minimal"], indirect=True)
def test_v5_malformed_input_syntax(repository):
    result, receipt = invoke(repository, extra=("--input", "missing-equals"))
    assert result.returncode == 2
    assert "error:" in result.stderr
    assert "can't open file" not in result.stderr
    assert not (repository[0] / "artifacts").exists()
    if receipt is not None:
        assert receipt is not None
        failed(result, receipt)


@pytest.mark.parametrize(
    "mode,status,last",
    [
        ("partial-json-failure", 29, "coverage-json"),
        ("wheel-build-failure", 31, "wheel"),
    ],
)
def test_v2_same_run_evidence_survives_phase_failure(repository, mode, status, last):
    root, bin_dir = repository
    # Seed complete evidence; coverage-clean must remove it before this run.
    for phase in ("coverage-json", "coverage-html", "wheel"):
        seeded = run([str(bin_dir / "make"), phase], root)
        assert seeded.returncode == 0
    result, receipt = invoke(repository, mode)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == status
    assert [p["name"] for p in receipt["phases"]] == PHASES[: PHASES.index(last) + 1]
    assert receipt["phases"][-1]["returncode"] == status
    if mode == "partial-json-failure":
        assert not (root / "artifacts/coverage/html/index.html").exists()
        assert receipt["coverage"] is not None, json.dumps(receipt["problems"])
        assert receipt["coverage"]["global"] == {
            "statements": {"covered": 5, "total": 5},
            "branches": {"covered": 2, "total": 4},
        }
        assert receipt["coverage"]["files"]["src/simrecon/sample.py"]["branches"] == {
            "covered": 1,
            "total": 2,
        }
    else:
        wheel = root / "dist/simrecon-1.2.0-py3-none-any.whl"
        assert receipt["artifact"] is not None, json.dumps(receipt["problems"])
        assert receipt["artifact"] == {
            "path": str(wheel.relative_to(root)),
            "size_bytes": wheel.stat().st_size,
            "sha256": digest(wheel),
            "version": "1.2.0",
        }


@pytest.mark.parametrize("identity_available", [False, True])
@pytest.mark.parametrize("destination", ["candidate.txt", ".git/config"])
def test_v4_output_protection_with_missing_tracked_file(
    repository, destination, identity_available
):
    root, _ = repository
    protected = root / destination
    original = protected.read_bytes()
    (root / "scripts/branchless.py").unlink()
    if not identity_available:
        (root / ".git/HEAD").unlink()
    result, _ = invoke(repository, extra=("--receipt", destination))
    assert result.returncode != 0
    assert protected.read_bytes() == original, f"protected output overwritten: {destination}"
    assert not (root / "scripts/branchless.py").exists()


def test_v4_unavailable_final_identity_fails(repository):
    result, receipt = invoke(repository, "unavailable-final-identity")
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert receipt["after"] is None or receipt["after"]["commit"] is None


def test_v4_output_directory_symlink_cannot_write_git_metadata(repository):
    root, _ = repository
    metadata = {
        p.relative_to(root / ".git"): p.read_bytes()
        for p in (root / ".git").rglob("*")
        if p.is_file()
    }
    (root / "scripts/branchless.py").unlink()
    (root / "artifacts").mkdir()
    (root / "artifacts/verification").symlink_to(root / ".git", target_is_directory=True)
    result, _ = invoke(repository)
    assert result.returncode != 0
    after = {
        p.relative_to(root / ".git"): p.read_bytes()
        for p in (root / ".git").rglob("*")
        if p.is_file()
    }
    assert after == metadata, sorted(
        str(name) for name in set(after) | set(metadata) if after.get(name) != metadata.get(name)
    )


@pytest.mark.parametrize("identity_available", [False, True])
def test_v4_tracked_phase_logs_preserved_with_missing_file(repository, identity_available):
    root, _ = repository
    result, receipt = invoke(repository)
    assert result.returncode == 0
    assert receipt is not None
    # Use public receipt paths only to select destinations. Sentinel bytes are
    # independently chosen; product output supplies no expected content.
    names = [phase["log"] for phase in receipt["phases"]]
    sentinel = b"tracked log destination must survive\n"
    for name in names:
        (root / name).write_bytes(sentinel)
        git(root, "add", "-f", name)
    git(root, "commit", "-qm", "tracked output protection fixture")
    (root / "scripts/branchless.py").unlink()
    if not identity_available:
        (root / ".git/HEAD").unlink()
    result, _ = invoke(repository)
    assert result.returncode != 0
    for name in names:
        assert (root / name).read_bytes() == sentinel, f"tracked phase log overwritten: {name}"


@pytest.fixture
def linked_repository(repository, tmp_path, monkeypatch):
    """Create a disposable linked worktree with independently located metadata."""
    root, bin_dir = repository
    linked = tmp_path / "linked"
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")
    git(root, "worktree", "add", "-q", "-b", "receipt-linked", str(linked))
    private_git = Path(git(linked, "rev-parse", "--absolute-git-dir"))
    common_git = (linked / git(linked, "rev-parse", "--git-common-dir")).resolve()
    assert private_git != common_git
    assert common_git == root / ".git"
    assert (linked / ".git").is_file()
    return (linked, bin_dir), common_git


def test_v4_linked_worktree_shared_config_preserved(linked_repository):
    repository, common_git = linked_repository
    root, _ = repository
    config = common_git / "config"
    original_config = config.read_bytes()
    before_state = {
        "commit": git(root, "rev-parse", "HEAD"),
        "tree": git(root, "rev-parse", "HEAD^{tree}"),
        "status": git(root, "status", "--porcelain"),
        "refs": git(root, "show-ref"),
        "worktrees": git(root, "worktree", "list", "--porcelain"),
    }
    metadata = {
        p.relative_to(common_git): p.read_bytes() for p in common_git.rglob("*") if p.is_file()
    }
    git_pointer = (root / ".git").read_bytes()
    result, _ = invoke(repository, extra=("--receipt", str(config)))
    after_metadata = {
        p.relative_to(common_git): p.read_bytes() for p in common_git.rglob("*") if p.is_file()
    }
    assert config.read_bytes() == original_config, "shared Git config overwritten"
    assert result.returncode != 0
    assert after_metadata == metadata, "shared or per-worktree Git metadata changed"
    assert (root / ".git").read_bytes() == git_pointer
    assert {
        "commit": git(root, "rev-parse", "HEAD"),
        "tree": git(root, "rev-parse", "HEAD^{tree}"),
        "status": git(root, "status", "--porcelain"),
        "refs": git(root, "show-ref"),
        "worktrees": git(root, "worktree", "list", "--porcelain"),
    } == before_state


@pytest.mark.parametrize("mode", ["missing-metadata", "multiple-metadata", "duplicate-member"])
def test_v3_malformed_sole_wheel_metadata_or_archive(repository, mode):
    root, _ = repository
    result, receipt = invoke(repository, mode)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert receipt["artifact"] is None
    assert [phase["name"] for phase in receipt["phases"]] == PHASES
    assert all(phase["returncode"] == 0 for phase in receipt["phases"])
    assert receipt["before"] == receipt["after"]
    assert receipt["coverage"]["global"] == {
        "statements": {"covered": 5, "total": 5},
        "branches": {"covered": 4, "total": 4},
    }
    wheels = list((root / "dist").glob("*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as archive:
        names = archive.namelist()
        metadata_names = [name for name in names if name.endswith(".dist-info/METADATA")]
        assert len(metadata_names) == (
            0 if mode == "missing-metadata" else 2 if mode == "multiple-metadata" else 1
        )
        assert names.count("simrecon/__init__.py") == (2 if mode == "duplicate-member" else 1)


def assert_tag_wheel_fixture(root, mode):
    """Independently verify sole fixture tags and every RECORD hash and size."""
    suffix, tags = TAG_WHEELS[mode]
    wheels = list((root / "dist").glob("*.whl"))
    assert [wheel.name for wheel in wheels] == [f"simrecon-1.2.0-{suffix}.whl"]
    info = "simrecon-1.2.0.dist-info"
    with zipfile.ZipFile(wheels[0]) as archive:
        wheel_text = archive.read(f"{info}/WHEEL").decode("ascii")
        assert (
            tuple(
                line.removeprefix("Tag: ")
                for line in wheel_text.splitlines()
                if line.startswith("Tag: ")
            )
            == tags
        )
        rows = list(csv.reader(archive.read(f"{info}/RECORD").decode("ascii").splitlines()))
        assert {row[0] for row in rows} == set(archive.namelist())
        assert len(rows) == len(archive.namelist())
        for name, fingerprint, size in rows:
            if name == f"{info}/RECORD":
                assert (fingerprint, size) == ("", "")
            else:
                data = archive.read(name)
                expected = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
                assert fingerprint == f"sha256={expected.decode('ascii')}"
                assert int(size) == len(data)


@pytest.mark.parametrize(
    "mode",
    [
        "tag-missing-component",
        "tag-empty-abi",
        "tag-platform-mismatch",
        "tag-incomplete-expansion",
        "tag-extra-expansion",
    ],
)
def test_v3_declared_wheel_tags_rejected(repository, mode):
    result, receipt = invoke(repository, mode)
    assert_tag_wheel_fixture(repository[0], mode)
    assert receipt is not None
    failed(result, receipt)
    assert result.returncode == 1
    assert receipt["artifact"] is None
    assert [item["name"] for item in receipt["phases"]] == PHASES
    assert all(item["returncode"] == 0 for item in receipt["phases"])
    assert receipt["before"] == receipt["after"]


@pytest.mark.parametrize("mode", ["tag-valid-compressed", "tag-valid-build-platform"])
def test_v1_declared_wheel_tags_accepted(repository, mode):
    root, _ = repository
    result, receipt = invoke(repository, mode)
    assert_tag_wheel_fixture(root, mode)
    assert result.returncode == 0, result.stderr
    assert receipt is not None
    assert receipt["result"] == "passed"
    assert receipt["problems"] == []
    wheels = list((root / "dist").glob("*.whl"))
    assert len(wheels) == 1
    assert receipt["artifact"] == {
        "path": str(wheels[0].relative_to(root)),
        "size_bytes": wheels[0].stat().st_size,
        "sha256": digest(wheels[0]),
        "version": "1.2.0",
    }
    assert [item["name"] for item in receipt["phases"]] == PHASES
