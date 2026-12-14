"""Public installed demonstration, tied to the independent matched CE08 case."""

from __future__ import annotations

import subprocess
import sys
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from ce08_error_budget import gamma
from ce08_finite_math import Array
from ce08_recovery_budget import bounds, physical_observer_bounds
from ce08_recovery_model import coordinates, expected, registration
from demo_fixture import ARCHIVE, regenerate


def demo_module() -> ModuleType:
    # Import the submodule directly. The archive check can run independently.
    return import_module("simrecon.demo")


def test_archive_matches_independent_acquisition() -> None:
    reference = regenerate()
    # The registered rounding margins justify exact raw and transfer cells.
    # Use the two-observer libm and direct-sum envelopes on continuous fields.
    errors = physical_observer_bounds(registration(), reference["transfer"])
    with np.load(ARCHIVE, allow_pickle=False) as archive:
        assert sorted(archive.files) == sorted(reference)
        for key in ("raw", "transfer"):
            np.testing.assert_array_equal(archive[key], reference[key], strict=True)
        for key, error in (("truth", errors["truth"]), ("average", errors["conventional"])):
            np.testing.assert_allclose(
                archive[key], reference[key], strict=True, rtol=0, atol=error
            )


def assert_declarations(settings: dict[str, Any], p: dict[str, Any]) -> None:
    metadata = p["workflow_metadata"]
    assert settings["specimen_identity"] == {
        "id": metadata["specimen_id"],
        "intensity_unit": metadata["intensity_unit"],
    }
    assert settings["transfer_identity"] == {
        "id": metadata["transfer_id"],
        "intensity_unit": metadata["transfer_intensity_unit"],
        "optics": p["optics"],
    }
    assert settings["optics"] == p["optics"]
    assert settings["carrier"]["search_carriers"] is False
    acquisition = settings["acquisition"]
    preparation = p["preparation"]
    assert np.shape(acquisition["flatfield_slope"]) == (8, 8)
    assert np.shape(settings["exposure_background"]) == (1, 1, 5, 4)
    np.testing.assert_array_equal(
        acquisition["flatfield_slope"], np.full((8, 8), preparation["flatfield_slope"])
    )
    np.testing.assert_array_equal(
        settings["exposure_background"], np.full((1, 1, 5, 4), preparation["exposure_background"])
    )
    # Check the declared values without mandating redundant default keywords.
    # The reconstruction below also exercises the effective settings.
    for given, registered in (
        (settings, metadata),
        (acquisition, {**metadata, **p["sampling"], **preparation}),
        (settings["carrier"], p["carrier"]),
        (settings["filtering"], p["filtering"]),
    ):
        for key in (given.keys() & registered.keys()) - {"flatfield_slope"}:
            assert given[key] == registered[key]


def assert_relative_error(image: Array, truth: Array) -> None:
    demo = demo_module()
    before = image.copy()
    value = demo.check_recovery(image)
    np.testing.assert_array_equal(image, before, strict=True)
    assert isinstance(value, float)
    # Both computations use exactly the loaded grid. Allow two binary64
    # squared-norm reductions per ratio, subtraction, roots and division.
    relative = np.linalg.norm(before[0] - truth) / np.linalg.norm(truth)
    assert value == pytest.approx(relative, rel=gamma(16 * image.size), abs=0)


def test_loaded_example_drives_both_reconstructions() -> None:
    from simrecon import reconstruct_summary, reconstruct_workflow

    demo = demo_module()
    p = registration()
    with np.load(ARCHIVE, allow_pickle=False) as archive:
        raw, h = archive["raw"], archive["transfer"]
        reference = expected(p, raw, h)
        tolerance = bounds(raw, h, p, reference)
        specimen, settings, truth, average = demo.load_example()
        np.testing.assert_array_equal(specimen, raw, strict=True)
        np.testing.assert_array_equal(truth, archive["truth"], strict=True)
        np.testing.assert_array_equal(average, archive["average"], strict=True)
    assert isinstance(settings, dict)
    assert_declarations(settings, p)
    full = reconstruct_workflow(specimen, **settings)
    summary = reconstruct_summary(specimen, **settings)
    np.testing.assert_array_equal(full.transfer.samples, h, strict=True)
    assert full.parameters.branches == summary.branches == (("known",),)
    for fit in (full.parameters, summary):
        np.testing.assert_allclose(
            fit.modulation[0, 0], reference["modulation"], rtol=0, atol=tolerance["modulation_atol"]
        )
    for result in (full, summary):
        assert result.intensity_unit == p["workflow_metadata"]["intensity_unit"]
        for labels, grid in zip(
            (result.x_um, result.y_um, result.z_um), coordinates(True), strict=True
        ):
            np.testing.assert_array_equal(labels, grid)
        np.testing.assert_allclose(
            result.image,
            reference["image"][None],
            strict=True,
            rtol=0,
            atol=tolerance["image_atol"],
        )
        assert_relative_error(result.image, truth)


def test_loads_do_not_share_settings_or_arrays() -> None:
    demo = demo_module()
    raw, settings, truth, average = demo.load_example()
    other_raw, other, other_truth, other_average = demo.load_example()
    assert settings is not other
    for key in (
        "acquisition",
        "optics",
        "carrier",
        "filtering",
        "specimen_identity",
        "transfer_identity",
    ):
        assert settings[key] is not other[key]
    assert settings["transfer_identity"]["optics"] is not other["transfer_identity"]["optics"]
    for first, second in (
        (raw, other_raw),
        (truth, other_truth),
        (average, other_average),
        (settings["exposure_background"], other["exposure_background"]),
        (settings["acquisition"]["flatfield_slope"], other["acquisition"]["flatfield_slope"]),
        (settings["transfer"].samples, other["transfer"].samples),
    ):
        assert not np.shares_memory(first, second)


def test_exact_and_close_signed_images_pass_without_rescaling() -> None:
    demo = demo_module()
    _, _, truth, _ = demo.load_example()
    assert_relative_error(truth[None], truth)
    # Concentrate all error in one voxel of one plane, on a strided input.
    # A per-plane threshold or a maximum-error test would reject this.
    image = np.empty((1, 4, 16, 32))[:, :, :, ::2]
    image[0] = truth
    image[0, -1, 2, 3] += 0.034999 * np.linalg.norm(truth)
    assert_relative_error(image, truth)


def test_failed_recovery_never_fits_gain_registers_or_clips() -> None:
    demo = demo_module()
    _, _, truth, average = demo.load_example()
    for grid in (
        truth * 1.035001,
        np.roll(truth, 1, axis=-1),
        np.maximum(truth, -0.5),
        np.minimum(truth, 0.5),
        average,
    ):
        image = grid[None]
        before = image.copy()
        with pytest.raises(ValueError):
            demo.check_recovery(image)
        np.testing.assert_array_equal(image, before, strict=True)


def test_domain_is_plain_float64_with_exact_time_and_grid_axes() -> None:
    demo = demo_module()
    _, _, truth, _ = demo.load_example()
    image = truth[None]
    # Every case is close or exact if blindly coerced, reshaped or broadcast.
    for invalid in (
        image.tolist(),
        np.ma.array(image),
        image.astype(np.float32),
        image.astype(np.complex128),
        truth,
        image[:, :1],
        np.repeat(image, 2, axis=0),
        image.reshape(1, 16, 4, 16),
    ):
        with pytest.raises(ValueError):
            demo.check_recovery(invalid)


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf, np.finfo(float).max])
def test_nonfinite_or_overflow_is_a_failed_check(bad: float) -> None:
    demo = demo_module()
    _, _, truth, _ = demo.load_example()
    image = truth[None].copy()
    image[0, -1, -1, -1] = bad
    before = image.copy()
    with np.errstate(over="raise", invalid="raise"), pytest.raises(ValueError):
        demo.check_recovery(image)
    np.testing.assert_array_equal(image, before, strict=True)


def test_module_runs_from_an_empty_directory(tmp_path: Path) -> None:
    # The separate wheel check covers installation and the human report.
    command = subprocess.run(
        [sys.executable, "-m", "simrecon.demo"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert command.returncode == 0, command.stderr
    assert command.stdout.strip()
    assert not list(tmp_path.iterdir())
