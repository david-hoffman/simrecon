"""Prove diagnostic locations, messages and statuses survive source suppression."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "scripts/source_free_check.py"


def execute(
    mode: str, *arguments: str, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HARNESS), "--timeout", "30", mode, *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )


def test_python_warning_and_exception_preserve_diagnostics_without_source(tmp_path: Path) -> None:
    source = tmp_path / "direct.py"
    source.write_text(
        "import warnings\n"
        "warnings.warn('WARNING_MESSAGE_01', UserWarning)  # SOURCE_ONLY_WARNING_01\n"
        "raise RuntimeError('EXCEPTION_MESSAGE_01')  # SOURCE_ONLY_EXCEPTION_01\n"
    )
    result = execute("python", str(source))
    assert result.returncode == 1
    assert f"{source}:2: UserWarning: WARNING_MESSAGE_01" in result.stderr
    assert f'File "{source}", line 3' in result.stderr
    assert "RuntimeError: EXCEPTION_MESSAGE_01" in result.stderr
    assert "SOURCE_ONLY_" not in result.stdout + result.stderr


def test_python_subprocess_inherits_source_free_diagnostics(tmp_path: Path) -> None:
    child = tmp_path / "child.py"
    child.write_text(
        "import warnings\n"
        "warnings.warn('CHILD_WARNING_02', DeprecationWarning) # SOURCE_ONLY_CHILD_WARNING_02\n"
        "raise ValueError('CHILD_EXCEPTION_02') # SOURCE_ONLY_CHILD_EXCEPTION_02\n"
    )
    parent = tmp_path / "parent.py"
    parent.write_text(
        "import subprocess, sys\n"
        f"result = subprocess.run([sys.executable, {str(child)!r}])\n"
        "print('CHILD_STATUS', result.returncode)\n"
        "sys.exit(result.returncode)\n"
    )
    result = execute("python", str(parent))
    assert result.returncode == 1
    assert "CHILD_STATUS 1" in result.stdout
    assert f"{child}:2: DeprecationWarning: CHILD_WARNING_02" in result.stderr
    assert f'File "{child}", line 3' in result.stderr
    assert "ValueError: CHILD_EXCEPTION_02" in result.stderr
    assert "SOURCE_ONLY_" not in result.stdout + result.stderr


@pytest.mark.parametrize("entry", ["pytest", "module", "embedded", "child"])
def test_pytest_failure_and_warning_retain_identity_without_source(
    tmp_path: Path, entry: str
) -> None:
    source = tmp_path / "test_failure.py"
    source.write_text(
        "import warnings\n"
        "def test_diagnostic():\n"
        "    warnings.warn('PYTEST_WARNING_03', UserWarning) # SOURCE_ONLY_PYTEST_WARNING_03\n"
        "    local_only = 'LOCAL_ONLY_PYTEST_03'\n"
        "    assert 'ASSERT_ONLY_PYTEST_03' == '' # SOURCE_ONLY_PYTEST_FAILURE_03\n"
        "def test_diagnostic_passes():\n"
        "    pass\n"
        "def test_unselected():\n"
        "    raise RuntimeError('unexpected selection')\n"
    )
    arguments = [
        "-q",
        "-k",
        "diagnostic",
        "--tb=long",
        "--full-trace",
        "--showlocals",
        "--assert=rewrite",
        str(source),
    ]
    if entry == "pytest":
        result = execute("pytest", *arguments)
    elif entry == "module":
        result = execute("python", "-m", "pytest", *arguments)
    else:
        program = (
            "import pytest, sys; sys.exit(pytest.main(sys.argv[1:]))"
            if entry == "embedded"
            else "import subprocess, sys; "
            "sys.exit(subprocess.call([sys.executable, '-m', 'pytest', *sys.argv[1:]]))"
        )
        result = execute("python", "-c", program, *arguments)
    assert result.returncode == 1
    output = result.stdout + result.stderr
    assert f"{source}:5: AssertionError" in output
    assert f"{source}:3: UserWarning: PYTEST_WARNING_03" in output
    assert "1 failed, 1 passed, 1 deselected" in output
    assert "SOURCE_ONLY_" not in output
    assert "ASSERT_ONLY_" not in output
    assert "LOCAL_ONLY_" not in output


def test_syntax_error_and_exception_chain_do_not_render_source(tmp_path: Path) -> None:
    syntax = tmp_path / "syntax.py"
    syntax.write_text("if SOURCE_ONLY_SYNTAX_04\n")
    result = execute("python", str(syntax))
    assert result.returncode == 1
    assert "SyntaxError: expected ':'" in result.stderr
    assert str(syntax) in result.stderr
    assert "SOURCE_ONLY_" not in result.stderr
    chain = tmp_path / "chain.py"
    chain.write_text(
        "try:\n"
        "    raise ValueError('CAUSE_MESSAGE_04') # SOURCE_ONLY_CAUSE_04\n"
        "except ValueError as error:\n"
        "    raise RuntimeError('OUTER_MESSAGE_04') from error # SOURCE_ONLY_OUTER_04\n"
    )
    result = execute("python", str(chain))
    assert result.returncode == 1
    assert "ValueError: CAUSE_MESSAGE_04" in result.stderr
    assert "RuntimeError: OUTER_MESSAGE_04" in result.stderr
    assert "direct cause" in result.stderr
    assert "SOURCE_ONLY_" not in result.stderr


@pytest.mark.parametrize("flag", ["-I", "-S", "-E", "-ES", "-IS"])
def test_environment_disabling_flags_fail_explicitly(flag: str) -> None:
    result = execute("python", flag, "-c", "print('should not run')")
    assert result.returncode == 1
    assert "disable the inherited diagnostic environment" in result.stderr
    assert "should not run" not in result.stdout


@pytest.mark.parametrize("entry", ["module", "embedded", "environment"])
def test_optimized_pytest_rejected_before_collection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    source = tmp_path / "test_optimized.py"
    source.write_text(
        "print('COLLECTION_STARTED')\n"
        "def test_failure():\n"
        "    assert False, 'real failure'  # SOURCE_ONLY_ASSERTION\n"
    )
    arguments = ["-q", "-s", str(source)]
    if entry == "environment":
        monkeypatch.setenv("PYTHONOPTIMIZE", "1")
        result = execute("pytest", *arguments, cwd=tmp_path)
    elif entry == "embedded":
        program = "import pytest, sys; sys.exit(pytest.main(sys.argv[1:]))"
        result = execute("python", "-OO", "-c", program, *arguments, cwd=tmp_path)
    else:
        result = execute("python", "-O", "-m", "pytest", *arguments, cwd=tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == pytest.ExitCode.USAGE_ERROR, output
    assert "assertions" in output and "-O" in output and "PYTHONOPTIMIZE" in output
    assert "COLLECTION_STARTED" not in output
    assert "SOURCE_ONLY_" not in output


def test_optimized_python_without_pytest_preserves_flags_and_status() -> None:
    program = "import sys; print('OPTIMIZE', sys.flags.optimize); sys.exit(7)"
    result = execute("python", "-O", "-c", program)
    assert result.returncode == 7
    assert "OPTIMIZE 1" in result.stdout


@pytest.mark.parametrize("mode", ["command", "module", "script"])
def test_literal_disabling_flags_after_program_boundary_are_preserved(
    tmp_path: Path, mode: str
) -> None:
    source = "import sys; print('PROGRAM_ARGUMENTS', sys.argv[1:])"
    program = tmp_path / "literal_arguments.py"
    program.write_text(source + "\n")
    arguments = (
        ["-c", source]
        if mode == "command"
        else ["-m", "literal_arguments"]
        if mode == "module"
        else [str(program)]
    )
    result = subprocess.run(
        [sys.executable, str(HARNESS), "python", *arguments, "-I", "-S", "-E"],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "PROGRAM_ARGUMENTS ['-I', '-S', '-E']" in result.stdout


def test_interpreter_option_values_and_attached_command_preserve_program_arguments() -> None:
    result = execute(
        "python",
        "-W",
        "ignore",
        "-X",
        "utf8",
        "--check-hash-based-pycs",
        "default",
        "-cimport sys; print('ATTACHED_ARGUMENTS', sys.argv[1:])",
        "-S",
    )
    assert result.returncode == 0, result.stderr
    assert "ATTACHED_ARGUMENTS ['-S']" in result.stdout


def subprocess_statement(kind: str) -> str:
    inner = (
        "import time; time.sleep(2) # SOURCE_ONLY_NESTED_TIMEOUT_11"
        if kind == "timeout"
        else "raise SystemExit(7) # SOURCE_ONLY_NESTED_CALLED_11"
    )
    option = "timeout=0.05" if kind == "timeout" else "check=True"
    return f"subprocess.run([sys.executable, '-c', {inner!r}], {option})"


def assert_subprocess_diagnostics(output: str, kind: str) -> None:
    assert sys.executable in output
    assert "SOURCE_ONLY_" not in output
    assert "time.sleep" not in output
    assert "raise SystemExit" not in output
    if kind == "timeout":
        assert "TimeoutExpired" in output
        assert "0.05 seconds" in output
    else:
        assert "CalledProcessError" in output
        assert "exit status 7" in output


def assert_pytest_failure_identity(output: str, source: Path, cwd: Path) -> None:
    for line in output.splitlines():
        if not line.startswith("FAILED "):
            continue
        nodeid = line.removeprefix("FAILED ")
        filename, separator, test_name = nodeid.partition("::")
        test_name = test_name.split(" - ", 1)[0]
        if (
            separator
            and test_name == "test_subprocess_failure"
            and (cwd / filename).resolve() == source.resolve()
        ):
            return
    raise AssertionError(f"No pytest failure identity resolves to {source}")


@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("directory", ["inputs", "inputs - legitimate"])
@pytest.mark.parametrize("summary", ["", " - CalledProcessError"])
def test_pytest_failure_identity_accepts_full_relative_and_absolute_paths(
    tmp_path: Path, absolute: bool, directory: str, summary: str
) -> None:
    source = tmp_path / directory / "test_nested.py"
    cwd = tmp_path / "invocation"
    filename = str(source) if absolute else os.path.relpath(source, cwd)
    output = f"FAILED {filename}::test_subprocess_failure{summary}\n"
    assert_pytest_failure_identity(output, source, cwd)


@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("directory", ["inputs", "inputs - legitimate"])
def test_pytest_failure_identity_rejects_a_different_path_with_the_same_basename(
    tmp_path: Path, absolute: bool, directory: str
) -> None:
    source = tmp_path / directory / "test_nested.py"
    wrong_source = tmp_path / "other" / source.name
    cwd = tmp_path / "invocation"
    filename = str(wrong_source) if absolute else os.path.relpath(wrong_source, cwd)
    output = f"FAILED {filename}::test_subprocess_failure\n"
    with pytest.raises(AssertionError, match="No pytest failure identity resolves to"):
        assert_pytest_failure_identity(output, source, cwd)


@pytest.mark.parametrize("layout", ["source-parent", "sibling-directory"])
@pytest.mark.parametrize("directory", ["inputs", "inputs - legitimate"])
def test_pytest_subprocess_failure_preserves_source_identity_across_cwd_layouts(
    tmp_path: Path, layout: str, directory: str
) -> None:
    source = tmp_path / directory / "test_nested.py"
    source.parent.mkdir()
    cwd = source.parent if layout == "source-parent" else tmp_path / "invocation" / "nested"
    cwd.mkdir(parents=True, exist_ok=True)
    source.write_text(
        "import subprocess, sys\n"
        "def test_subprocess_failure():\n"
        f"    {subprocess_statement('called')}\n"
    )
    result = execute("pytest", "-q", str(source), cwd=cwd)
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert_subprocess_diagnostics(output, "called")
    assert_pytest_failure_identity(output, source, cwd)
    assert "1 failed" in output


@pytest.mark.parametrize("kind", ["timeout", "called"])
@pytest.mark.parametrize("mode", ["direct", "print-exc", "exception-only", "snapshot"])
def test_nested_subprocess_exception_renderers_suppress_inline_source(
    tmp_path: Path, kind: str, mode: str
) -> None:
    statement = subprocess_statement(kind)
    source = tmp_path / "nested_exception.py"
    header = "import subprocess, sys, traceback\n"
    if mode == "direct":
        source.write_text(header + statement + "\n")
    else:
        renderer = {
            "print-exc": "traceback.print_exc()",
            "exception-only": "print(''.join(traceback.format_exception_only(error)))",
            "snapshot": (
                "print(''.join(traceback.TracebackException.from_exception("
                "error, capture_locals=True).format()))"
            ),
        }[mode]
        source.write_text(
            header + "try:\n    " + statement + "\nexcept Exception as error:\n"
            "    assert error.cmd[1] == '-c'\n"
            "    assert 'SOURCE_ONLY_' in error.cmd[2]\n"
            "    assert getattr(error, 'returncode', 7) == 7\n"
            "    assert getattr(error, 'timeout', 0.05) == 0.05\n"
            f"    {renderer}\n"
        )
    result = execute("python", str(source))
    assert result.returncode == (1 if mode == "direct" else 0)
    output = result.stdout + result.stderr
    assert_subprocess_diagnostics(output, kind)
    if mode != "exception-only":
        assert f'File "{source}", line' in output


@pytest.mark.parametrize("mode", ["chain", "group", "thread", "pytest"])
def test_nested_subprocess_errors_share_safe_chain_group_thread_and_pytest_diagnostics(
    tmp_path: Path, mode: str
) -> None:
    header = "import subprocess, sys, threading\n"
    timeout = subprocess_statement("timeout")
    called = subprocess_statement("called")
    if mode == "chain":
        body = (
            f"try:\n    {timeout}\nexcept subprocess.TimeoutExpired as first:\n"
            f"    try:\n        {called}\n"
            "    except subprocess.CalledProcessError as second:\n"
            "        raise second from first\n"
        )
    elif mode == "group":
        body = (
            "errors = []\n"
            f"try:\n    {timeout}\nexcept subprocess.TimeoutExpired as error:\n"
            "    errors.append(error)\n"
            f"try:\n    {called}\nexcept subprocess.CalledProcessError as error:\n"
            "    errors.append(error)\n"
            "raise ExceptionGroup('GROUP_MESSAGE_11', errors)\n"
        )
    elif mode == "thread":
        body = (
            f"def failure():\n    {called}\n"
            "thread = threading.Thread(target=failure)\nthread.start()\nthread.join()\n"
        )
    else:
        body = f"def test_subprocess_failure():\n    {called}\n"
    source = tmp_path / ("test_nested.py" if mode == "pytest" else "nested_shared.py")
    source.write_text(header + body)
    result = (
        execute("pytest", "-q", str(source)) if mode == "pytest" else execute("python", str(source))
    )
    assert result.returncode == (0 if mode == "thread" else 1)
    output = result.stdout + result.stderr
    assert_subprocess_diagnostics(output, "called")
    if mode == "pytest":
        assert_pytest_failure_identity(output, source, Path.cwd())
    else:
        assert str(source) in output
    if mode in ("chain", "group"):
        assert_subprocess_diagnostics(output, "timeout")
    if mode == "chain":
        assert "direct cause" in output
    if mode == "group":
        assert "GROUP_MESSAGE_11" in output
    if mode == "pytest":
        assert "1 failed" in output


def test_timeout_preserves_failure_status() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(HARNESS),
            "--timeout",
            "0.1",
            "python",
            "-c",
            "import time; time.sleep(10) # SOURCE_ONLY_TIMEOUT_06",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 1
    assert "TimeoutExpired" in result.stderr
    assert "0.1 seconds" in result.stderr
    assert sys.executable in result.stderr
    assert "python" in result.stderr
    assert "SOURCE_ONLY_" not in result.stdout + result.stderr
    assert "time.sleep" not in result.stdout + result.stderr


@pytest.mark.parametrize("legacy", [False, True])
def test_standard_exception_only_syntax_error_retains_diagnostics_without_source(
    tmp_path: Path, legacy: bool
) -> None:
    source = tmp_path / "exception_only.py"
    arguments = "type(error), error" if legacy else "error"
    source.write_text(
        "import traceback\n"
        "error = SyntaxError('SYNTAX_MESSAGE_08', "
        "('syntax-location.py', 7, 4, 'if SOURCE_ONLY_EXCEPTION_ONLY_08'))\n"
        f"print(''.join(traceback.format_exception_only({arguments})))\n"
    )
    result = execute("python", str(source))
    output = result.stdout + result.stderr
    assert result.returncode == 0
    assert 'File "syntax-location.py", line 7' in output
    assert "SyntaxError: SYNTAX_MESSAGE_08" in output
    assert "SOURCE_ONLY_" not in output


@pytest.mark.parametrize("timeout", ["0", "-1", "nan", "inf"])
def test_nonpositive_or_nonfinite_timeout_fails_before_command(timeout: str) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(HARNESS),
            "--timeout",
            timeout,
            "python",
            "-c",
            "print('should not run')",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 2
    assert "--timeout must be finite and positive" in result.stderr
    assert "should not run" not in result.stdout


def test_standard_caught_traceback_and_pytest_thread_warning_are_source_free(
    tmp_path: Path,
) -> None:
    source = tmp_path / "caught.py"
    source.write_text(
        "import traceback\n"
        "try:\n"
        "    raise ValueError('CAUGHT_MESSAGE_05') # SOURCE_ONLY_CAUGHT_05\n"
        "except ValueError:\n"
        "    traceback.print_exc()\n"
    )
    result = execute("python", str(source))
    assert result.returncode == 0
    assert "ValueError: CAUGHT_MESSAGE_05" in result.stderr
    assert f'File "{source}", line 3' in result.stderr
    assert "SOURCE_ONLY_" not in result.stderr
    source = tmp_path / "test_thread.py"
    source.write_text(
        "import threading\n"
        "def failure():\n"
        "    raise ValueError('THREAD_MESSAGE_05') # SOURCE_ONLY_THREAD_05\n"
        "def test_thread():\n"
        "    thread = threading.Thread(target=failure)\n"
        "    thread.start()\n"
        "    thread.join()\n"
    )
    result = execute("pytest", "-q", str(source))
    output = result.stdout + result.stderr
    assert result.returncode == 0
    assert "PytestUnhandledThreadExceptionWarning" in output
    assert "ValueError: THREAD_MESSAGE_05" in output
    assert str(source) in output
    assert "SOURCE_ONLY_" not in output


def test_existing_pythonpath_remains_available(tmp_path: Path) -> None:
    (tmp_path / "controlled_module.py").write_text("value = 'PYTHONPATH_PRESERVED'\n")
    result = subprocess.run(
        [
            sys.executable,
            str(HARNESS),
            "python",
            "-c",
            "import controlled_module; print(controlled_module.value)",
        ],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0
    assert "PYTHONPATH_PRESERVED" in result.stdout


@pytest.mark.parametrize("inherited", ["absent", "empty", "prepared", "interspersed"])
def test_cli_prepares_exact_tokens_and_preserves_other_entries(
    tmp_path: Path, inherited: str
) -> None:
    site = str(HARNESS.parent / "source_free_sitecustomize")
    path = str(tmp_path)
    inputs = {
        "absent": (None, None),
        "empty": ("", ""),
        "prepared": (site, "pytest_plugin"),
        "interspersed": (
            os.pathsep.join(["", path, site, path, "", site + "/.", site, site + "-other", ""]),
            ",unrelated_plugin,pytest_plugin,unrelated_plugin,,pytest_plugin.extra,"
            "pytest_plugin, pytest_plugin,PYTEST_PLUGIN,",
        ),
    }
    expected = {
        "PYTHONPATH": (
            os.pathsep.join([site, "", path, path, "", site + "/.", site + "-other", ""])
            if inherited == "interspersed"
            else site
        ),
        "PYTEST_PLUGINS": (
            "pytest_plugin,,unrelated_plugin,unrelated_plugin,,pytest_plugin.extra,"
            " pytest_plugin,PYTEST_PLUGIN,"
            if inherited == "interspersed"
            else "pytest_plugin"
        ),
        "SOURCE_FREE_SENTINEL": "  unchanged,value::value  ",
    }
    caller = {**os.environ, "SOURCE_FREE_SENTINEL": expected["SOURCE_FREE_SENTINEL"]}
    for name, value in zip(("PYTHONPATH", "PYTEST_PLUGINS"), inputs[inherited], strict=True):
        if value is None:
            caller.pop(name, None)
        else:
            caller[name] = value
    source = tmp_path / "environment.py"
    source.write_text(
        "import json, os\n"
        f"print(json.dumps({{name: os.environ[name] for name in {list(expected)!r}}}))\n"
    )
    result = subprocess.run(
        [sys.executable, str(HARNESS), "--timeout", "30", "python", str(source)],
        env=caller,
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected


def test_public_cli_leaves_its_callers_environment_unchanged(tmp_path: Path) -> None:
    site = str(HARNESS.parent / "source_free_sitecustomize")
    caller = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(tmp_path), site, "", site, ""]),
        "PYTEST_PLUGINS": "existing_plugin,pytest_plugin,,pytest_plugin,",
        "SOURCE_FREE_SENTINEL": " caller value ,: ",
    }
    wrapper = tmp_path / "in_process_cli.py"
    wrapper.write_text(
        "import os, runpy, sys\n"
        "before = dict(os.environ)\n"
        f"sys.argv = [{str(HARNESS)!r}, '--timeout', '30', 'python', '-c', "
        "\"print('CALLER_TARGET_EXECUTED')\"]\n"
        "try:\n"
        f"    runpy.run_path({str(HARNESS)!r}, run_name='__main__')\n"
        "except SystemExit as error:\n"
        "    print('CALLER_UNCHANGED', dict(os.environ) == before)\n"
        "    raise SystemExit(error.code)\n"
    )
    result = subprocess.run(
        [sys.executable, str(wrapper)],
        env=caller,
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "CALLER_TARGET_EXECUTED" in result.stdout
    assert "CALLER_UNCHANGED True" in result.stdout


def test_nested_cli_is_idempotent_and_keeps_startup_and_target_diagnostics(tmp_path: Path) -> None:
    site = str(HARNESS.parent / "source_free_sitecustomize")
    expected = {
        "PYTHONPATH": os.pathsep.join([site, str(tmp_path)]),
        "PYTEST_PLUGINS": "pytest_plugin,existing_plugin",
        "SOURCE_FREE_SENTINEL": " nested value ,: ",
    }
    caller = {
        **os.environ,
        **expected,
        "PYTHONPATH": os.pathsep.join([site, str(tmp_path), site]),
        "PYTEST_PLUGINS": "pytest_plugin,existing_plugin,pytest_plugin",
    }
    observer = f"json.dumps({{name: os.environ[name] for name in {list(expected)!r}}})"
    (tmp_path / "existing_plugin.py").write_text(
        "def pytest_sessionfinish():\n    print('NESTED_EXISTING_PLUGIN_ACTIVE')\n"
    )
    target = tmp_path / "test_nested_environment.py"
    target.write_text(
        "import json, os, warnings\n"
        f"print('TARGET_ENV', {observer}, flush=True)\n"
        "warnings.warn('TARGET_WARNING_16', UserWarning) # SOURCE_ONLY_TARGET_WARNING_16\n"
        "try:\n"
        "    raise ValueError('TARGET_CAUSE_16') # SOURCE_ONLY_TARGET_CAUSE_16\n"
        "except ValueError as error:\n"
        "    raise ImportError('TARGET_IMPORT_16') from error # SOURCE_ONLY_TARGET_IMPORT_16\n"
    )
    wrapper = tmp_path / "nested_wrapper.py"
    wrapper.write_text(
        "import json, os, subprocess, sys, warnings\n"
        f"print('WRAPPER_ENV', {observer}, flush=True)\n"
        "warnings.warn('WRAPPER_WARNING_16', UserWarning) # SOURCE_ONLY_WRAPPER_WARNING_16\n"
        f"result = subprocess.run([sys.executable, {str(HARNESS)!r}, '--timeout', '30', "
        f"'python', '-m', 'pytest', '-q', '-s', {str(target)!r}])\n"
        "print('NESTED_STATUS', result.returncode)\n"
        "sys.exit(result.returncode)\n"
    )
    result = subprocess.run(
        [sys.executable, str(HARNESS), "--timeout", "30", "python", str(wrapper)],
        cwd=tmp_path,
        env=caller,
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    for label in ("WRAPPER_ENV", "TARGET_ENV"):
        records = [
            line.removeprefix(label + " ")
            for line in result.stdout.splitlines()
            if line.startswith(label + " ")
        ]
        assert len(records) == 1, output
        assert json.loads(records[0]) == expected
    assert "NESTED_STATUS 2" in output
    assert "NESTED_EXISTING_PLUGIN_ACTIVE" in output
    assert f"{wrapper}:3: UserWarning: WRAPPER_WARNING_16" in output
    assert f"{target}:3: UserWarning: TARGET_WARNING_16" in output
    assert "ValueError: TARGET_CAUSE_16" in output
    assert "ImportError: TARGET_IMPORT_16" in output
    assert "direct cause" in output
    assert f'File "{target}", line 5' in output
    assert f'File "{target}", line 7' in output
    assert "SOURCE_ONLY_" not in output


@pytest.mark.parametrize("entry", ["module", "initial_conftest", "nested_conftest"])
@pytest.mark.parametrize("failure", ["syntax", "import"])
def test_pytest_collection_errors_preserve_diagnostics_without_source(
    tmp_path: Path, entry: str, failure: str
) -> None:
    directory = tmp_path / "nested" if entry == "nested_conftest" else tmp_path
    directory.mkdir(exist_ok=True)
    source = directory / ("test_collection.py" if entry == "module" else "conftest.py")
    if failure == "syntax":
        source.write_text("if SOURCE_ONLY_COLLECTION_SYNTAX\n")
        expected = ["SyntaxError: expected ':'", f'File "{source}", line 1']
    else:
        source.write_text(
            "try:\n"
            "    raise ValueError('COLLECTION_CAUSE') # SOURCE_ONLY_COLLECTION_CAUSE\n"
            "except ValueError as error:\n"
            "    raise ImportError('COLLECTION_IMPORT') from error "
            "# SOURCE_ONLY_COLLECTION_IMPORT\n"
        )
        expected = [
            "ValueError: COLLECTION_CAUSE",
            "ImportError: COLLECTION_IMPORT",
            "direct cause",
            f'File "{source}", line 2',
            f'File "{source}", line 4',
        ]
    if entry != "module":
        (directory / "test_inert.py").write_text("def test_inert():\n    pass\n")
    result = execute("pytest", "-q", str(tmp_path), cwd=tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == (4 if entry == "initial_conftest" else 2), output
    for diagnostic in expected:
        assert diagnostic in output
    assert "SOURCE_ONLY_" not in output
    assert "importlib.import_module(" not in output
    assert "return _bootstrap." not in output
    assert "mod = import_path(" not in output


@pytest.mark.parametrize("explicit_cause", [False, True])
def test_pytest_collection_runtime_chain_preserves_diagnostics_without_source(
    tmp_path: Path, explicit_cause: bool
) -> None:
    source = tmp_path / "test_chain.py"
    suffix = " from error" if explicit_cause else ""
    source.write_text(
        "try:\n"
        "    raise ValueError('COLLECTION_RUNTIME_CAUSE') # SOURCE_ONLY_RUNTIME_CAUSE\n"
        "except ValueError as error:\n"
        f"    raise RuntimeError('COLLECTION_RUNTIME_OUTER'){suffix} "
        "# SOURCE_ONLY_RUNTIME_OUTER\n"
    )
    result = execute("pytest", "-q", str(source), cwd=tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "ValueError: COLLECTION_RUNTIME_CAUSE" in output
    assert "RuntimeError: COLLECTION_RUNTIME_OUTER" in output
    assert ("direct cause" if explicit_cause else "During handling") in output
    assert f'File "{source}", line 2' in output
    assert f'File "{source}", line 4' in output
    assert "SOURCE_ONLY_" not in output


def test_pytest_setup_import_failure_preserves_status_and_location(tmp_path: Path) -> None:
    source = tmp_path / "test_setup.py"
    source.write_text(
        "def setup_module():\n"
        "    raise ImportError('SETUP_IMPORT_MESSAGE') # SOURCE_ONLY_SETUP_IMPORT\n"
        "def test_inert():\n"
        "    pass\n"
    )
    result = execute("pytest", "-q", str(source), cwd=tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "ImportError: SETUP_IMPORT_MESSAGE" in output
    assert f"{source.name}::test_inert" in output
    assert "1 error" in output
    assert "SOURCE_ONLY_" not in output


@pytest.mark.parametrize("option", ["--help", "--version"])
def test_pytest_information_options_survive_broken_initial_conftest(
    tmp_path: Path, option: str
) -> None:
    (tmp_path / "conftest.py").write_text(
        "raise ImportError('BROKEN_CONFTEST') # SOURCE_ONLY_INFORMATION_CONFTEST\n"
    )
    result = execute("pytest", option, str(tmp_path), cwd=tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert ("usage:" if option == "--help" else "pytest ") in output
    assert "SOURCE_ONLY_" not in output


def test_python_pytest_inherits_collection_renderer_and_preserves_existing_plugins(
    tmp_path: Path,
) -> None:
    (tmp_path / "existing_plugin.py").write_text(
        "def pytest_sessionfinish():\n    print('EXISTING_PLUGIN_ACTIVE SOURCE_ONLY_USER_OUTPUT')\n"
    )
    source = tmp_path / "test_import.py"
    source.write_text("raise ImportError('INHERITED_IMPORT') # SOURCE_ONLY_IMPORT_CODE\n")
    result = subprocess.run(
        [sys.executable, str(HARNESS), "python", "-m", "pytest", "-q", str(source)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(tmp_path), "PYTEST_PLUGINS": "existing_plugin"},
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "ImportError: INHERITED_IMPORT" in output
    assert f'File "{source}", line 1' in output
    assert "EXISTING_PLUGIN_ACTIVE SOURCE_ONLY_USER_OUTPUT" in output
    assert "SOURCE_ONLY_IMPORT_CODE" not in output


def test_pytest_collection_import_mismatch_retains_its_specific_diagnostic(tmp_path: Path) -> None:
    for name in ("first", "second"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "test_duplicate.py").write_text("def test_inert():\n    pass\n")
    result = execute("pytest", "-q", str(tmp_path), cwd=tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "import file mismatch" in output
    assert "ImportPathMismatchError" in output
    assert str(tmp_path / "first" / "test_duplicate.py") in output
    assert str(tmp_path / "second" / "test_duplicate.py") in output
    assert "unique basename" in output
    assert "importlib.import_module(" not in output


@pytest.mark.parametrize("cause", ["syntax", "import"])
def test_pytest_caller_collecterror_retains_message_category_and_cause(
    tmp_path: Path, cause: str
) -> None:
    source = tmp_path / "test_custom.py"
    source.write_text("def test_inert():\n    pass\n")
    statement = (
        'compile("if SOURCE_ONLY_CALLER_INPUT\\n", "caller-input.txt", "exec")'
        if cause == "syntax"
        else "raise ImportError('CALLER_IMPORT_CAUSE') # SOURCE_ONLY_CALLER_IMPORT"
    )
    conftest = tmp_path / "conftest.py"
    conftest.write_text(
        "import pytest\n"
        "class DiagnosticCollector(pytest.Module):\n"
        "    def collect(self):\n"
        "        try:\n"
        f"            {statement}\n"
        "        except (SyntaxError, ImportError) as error:\n"
        "            raise self.CollectError('CALLER_CONTEXT: invalid configuration') from error\n"
        "@pytest.hookimpl(tryfirst=True)\n"
        "def pytest_pycollect_makemodule(module_path, parent):\n"
        "    return DiagnosticCollector.from_parent(parent, path=module_path)\n"
    )
    result = execute("pytest", "-q", str(source), cwd=tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "CollectError: CALLER_CONTEXT: invalid configuration" in output
    assert f'File "{conftest}", line 7' in output
    assert "direct cause" in output
    if cause == "syntax":
        assert "SyntaxError: expected ':'" in output
        assert 'File "caller-input.txt", line 1' in output
    else:
        assert "ImportError: CALLER_IMPORT_CAUSE" in output
        assert f'File "{conftest}", line 5' in output
    assert "SOURCE_ONLY_" not in output


def finalizer_definition() -> str:
    """Use a real finalizer with source and local markers distinct from its message."""
    return (
        "class Broken:\n"
        "    def __del__(self):\n"
        "        local_only = 'LOCAL_ONLY_UNRAISABLE_12'\n"
        "        raise RuntimeError('UNRAISABLE_MESSAGE_12') # SOURCE_ONLY_UNRAISABLE_12\n"
    )


def finalizer_program(timing: str, status: int) -> str:
    return (
        finalizer_definition()
        + "value = Broken()\n"
        + ("del value\n" if timing == "explicit" else "")
        + f"raise SystemExit({status})\n"
    )


def assert_unraisable_diagnostic(output: str, source: Path) -> None:
    assert "RuntimeError: UNRAISABLE_MESSAGE_12" in output
    assert f'File "{source}", line 4' in output
    assert "SOURCE_ONLY_" not in output
    assert "LOCAL_ONLY_" not in output


@pytest.mark.parametrize("timing", ["explicit", "shutdown"])
@pytest.mark.parametrize("status", [0, 7])
def test_python_finalization_preserves_diagnostic_and_native_status_without_source(
    tmp_path: Path, timing: str, status: int
) -> None:
    source = tmp_path / "finalizer.py"
    source.write_text(finalizer_program(timing, status))
    result = execute("python", str(source))
    assert result.returncode == status
    assert_unraisable_diagnostic(result.stdout + result.stderr, source)


def test_python_child_inherits_unraisable_renderer_and_preserves_failure(tmp_path: Path) -> None:
    child = tmp_path / "child_finalizer.py"
    child.write_text(finalizer_program("explicit", 7))
    parent = tmp_path / "parent_finalizer.py"
    parent.write_text(
        "import subprocess, sys\n"
        f"result = subprocess.run([sys.executable, {str(child)!r}])\n"
        "print('CHILD_STATUS', result.returncode)\n"
        "sys.exit(result.returncode)\n"
    )
    result = execute("python", str(parent))
    assert result.returncode == 7
    assert "CHILD_STATUS 7" in result.stdout
    assert_unraisable_diagnostic(result.stdout + result.stderr, child)


@pytest.mark.parametrize("action", ["ignore", "always", "error"])
@pytest.mark.parametrize("origin", ["explicit", "resource-finalization"])
def test_python_resource_warning_filters_preserve_meaning_location_and_status(
    tmp_path: Path, action: str, origin: str
) -> None:
    source = tmp_path / "resource_warning.py"
    source.write_text(
        "import warnings\nvalue = open(__file__)\ndel value # SOURCE_ONLY_RESOURCE_13\n"
        if origin == "resource-finalization"
        else "import warnings\n"
        "warnings.warn('RESOURCE_MESSAGE_13', ResourceWarning) # SOURCE_ONLY_RESOURCE_13\n"
    )
    result = execute("python", f"-W{action}::ResourceWarning", str(source))
    output = result.stdout + result.stderr
    assert result.returncode == (1 if origin == "explicit" and action == "error" else 0)
    assert "SOURCE_ONLY_" not in output
    if action == "ignore":
        assert "ResourceWarning" not in output
    else:
        message = "unclosed file" if origin == "resource-finalization" else "RESOURCE_MESSAGE_13"
        line = 3 if origin == "resource-finalization" else 2
        assert f"ResourceWarning: {message}" in output
        if action == "error":
            assert f'File "{source}", line {line}' in output
        else:
            assert f"{source}:{line}: ResourceWarning:" in output


def test_python_warning_promoted_during_finalization_retains_authored_message(
    tmp_path: Path,
) -> None:
    source = tmp_path / "promoted_finalizer.py"
    source.write_text(
        "import warnings\n"
        "class Broken:\n"
        "    def __del__(self):\n"
        "        local_only = 'LOCAL_ONLY_PROMOTED_14'\n"
        "        warnings.warn('PROMOTED_MESSAGE_14', ResourceWarning) # SOURCE_ONLY_PROMOTED_14\n"
        "value = Broken()\n"
        "del value\n"
    )
    result = execute("python", "-Werror::ResourceWarning", str(source))
    output = result.stdout + result.stderr
    assert result.returncode == 0
    assert "ResourceWarning: PROMOTED_MESSAGE_14" in output
    assert f'File "{source}", line 5' in output
    assert "SOURCE_ONLY_" not in output
    assert "LOCAL_ONLY_" not in output


@pytest.mark.parametrize("mode", ["pytest", "python"])
@pytest.mark.parametrize("action", ["always", "error", "ignore"])
def test_pytest_unraisable_interception_preserves_selected_warning_policy(
    tmp_path: Path, mode: str, action: str
) -> None:
    source = tmp_path / "test_finalizer.py"
    source.write_text(
        finalizer_definition() + "def test_unraisable():\n    value = Broken()\n    del value\n"
    )
    arguments = ["-q", "-W", f"{action}::pytest.PytestUnraisableExceptionWarning", str(source)]
    result = execute(
        mode, *(["-m", "pytest"] if mode == "python" else []), *arguments, cwd=tmp_path
    )
    output = result.stdout + result.stderr
    assert result.returncode == (1 if action == "error" else 0), output
    assert ("1 failed" if action == "error" else "1 passed") in output
    assert "SOURCE_ONLY_" not in output
    assert "LOCAL_ONLY_" not in output
    if action == "ignore":
        assert "PytestUnraisableExceptionWarning" not in output
        assert "UNRAISABLE_MESSAGE_12" not in output
    else:
        assert "PytestUnraisableExceptionWarning" in output
        assert "test_finalizer.py::test_unraisable" in output
        assert_unraisable_diagnostic(output, source)
        if action == "always":
            assert "1 warning" in output


@pytest.mark.parametrize("mode", ["pytest", "python"])
def test_pytest_grouped_unraisable_errors_preserve_each_cause_without_source(
    tmp_path: Path, mode: str
) -> None:
    source = tmp_path / "test_finalizer_group.py"
    source.write_text(
        finalizer_definition()
        + finalizer_definition()
        .replace("Broken", "AnotherBroken")
        .replace("UNRAISABLE_MESSAGE_12", "SECOND_UNRAISABLE_MESSAGE_15")
        + "def test_unraisable_group():\n"
        "    first = Broken()\n"
        "    second = AnotherBroken()\n"
        "    del first, second\n"
    )
    arguments = ["-q", "-W", "error::pytest.PytestUnraisableExceptionWarning", str(source)]
    result = execute(
        mode, *(["-m", "pytest"] if mode == "python" else []), *arguments, cwd=tmp_path
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "1 failed" in output
    assert "test_finalizer_group.py::test_unraisable_group" in output
    assert "ExceptionGroup" in output
    assert "PytestUnraisableExceptionWarning" in output
    assert_unraisable_diagnostic(output, source)
    assert "RuntimeError: SECOND_UNRAISABLE_MESSAGE_15" in output
    assert f'File "{source}", line 8' in output
