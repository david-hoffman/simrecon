"""Apply source-free diagnostics to direct and inherited pytest sessions."""

from __future__ import annotations

import sys
import traceback
from collections.abc import Generator
from typing import Any

import pytest
from _pytest.assertion.rewrite import AssertionRewritingHook
from _pytest.config import ConftestImportFailure
from _pytest.pathlib import ImportPathMismatchError
from _pytest.python import importtestmodule


@pytest.hookimpl(wrapper=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> Generator[None]:
    """Disable assertion rewriting before conftest and test modules are imported."""
    if sys.flags.optimize:
        raise pytest.UsageError(
            "Source-free pytest requires plain assertions, which optimized Python removes. "
            "Run without -O or -OO and unset PYTHONOPTIMIZE."
        )
    # Pytest installs its rewriter before loading PYTEST_PLUGINS. Changing the parsed
    # assertion mode alone would still expose expressions in embedded pytest runs.
    hook = early_config.pluginmanager.rewrite_hook
    if isinstance(hook, AssertionRewritingHook) and hook in sys.meta_path:
        sys.meta_path.remove(hook)
    try:
        yield
    except ConftestImportFailure as error:
        # Pytest handles help/version failures itself without printing a traceback.
        # These parsed early options precede Config.option being populated.
        options = early_config.known_args_namespace
        if options.help or options.version:
            raise
        diagnostic = "".join(traceback.format_exception(error.cause))
        raise pytest.UsageError(
            f"ImportError while loading conftest '{error.path}'.\n{diagnostic}"
        ) from error


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Apply the harness rendering options after parsing even for pytest.main()."""
    config.option.tbstyle = "line"
    config.option.fulltrace = False
    config.option.showlocals = False
    config.option.assertmode = "plain"


def pytest_exception_interact(
    call: pytest.CallInfo[Any], report: pytest.CollectReport | pytest.TestReport
) -> None:
    """Keep collection and promoted unraisable diagnostics source-free."""
    if (
        isinstance(report, pytest.TestReport)
        and call.excinfo is not None
        and isinstance(call.excinfo.value, pytest.PytestUnraisableExceptionWarning)
    ):
        report.longrepr = "".join(traceback.format_exception(call.excinfo.value))
    if isinstance(report, pytest.CollectReport):
        assert call.excinfo is not None
        exception = call.excinfo.value
        origin = exception.__traceback__
        while origin is not None and origin.tb_next is not None:
            origin = origin.tb_next
        # Only pytest's own importer embeds rendered source in this wrapper.
        # Caller-authored CollectError messages and categories must survive.
        # Use the raising code's identity, never rendered text or source lines.
        if (
            type(exception) is pytest.Collector.CollectError
            and isinstance(exception.__cause__, (SyntaxError, ImportError))
            and not isinstance(exception.__cause__, ImportPathMismatchError)
            and origin is not None
            and origin.tb_frame.f_code is importtestmodule.__code__
        ):
            exception = exception.__cause__
        report.longrepr = "".join(traceback.format_exception(exception))
