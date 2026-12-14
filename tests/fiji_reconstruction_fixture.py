"""Real public reconstruction inputs and an isolated I/O probe for FIJI140."""

from __future__ import annotations

import importlib
import math
import resource
import signal
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import simrecon
from reconstruction_summary_fixture import analytical_case, scenario, workload

MAX32 = float.fromhex("0x1.fffffep+127")
PRIVATE = "opaque-owner-140"


def selected(case: dict[str, Any], index: int) -> None:
    raw = case["specimen"]
    case["specimen"] = simrecon.declare_acquisition(
        np.stack([raw + 3, -raw]),
        config=dict(
            version=1,
            acquisition_kind="specimen_sim",
            axes=["channel", "time", "orientation", "phase", "z", "y", "x"],
            intensity_unit=case["specimen_identity"]["intensity_unit"],
            wavelengths_nm={"0": 777.0},
        ),
        original_metadata={"owner": PRIVATE},
    )
    case["channel_index"] = index


def reconstruction(name: str) -> Any:
    if name == "full":
        case = workload((2, 2, 4, 12, 16))
        case["acquisition"].update(dxy_um=0.71, dz_um=1.13, lateral_zoom=1.5, axial_zoom=2)
        selected(case, 1)
        return simrecon.reconstruct_workflow(**case)
    if name == "literal":
        case = scenario("literal-z")
        case["acquisition"].update(dz_um=0.337)
        selected(case, 0)
        return simrecon.reconstruct_summary(**case)
    if name == "fractional":
        case = scenario("fractional")
        case["specimen_identity"]["intensity_unit"] = "µ \x00 \n ]]> <& 🧪"
        return simrecon.reconstruct_summary(**case)
    assert name == "strided"
    summary = simrecon.reconstruct_summary(**analytical_case())
    # Tie to even in both directions at one, both zeros, both signs of the
    # minimum subnormal, the first double above half that minimum, and maxima.
    values = [
        1 + 2**-24,
        1 + 3 * 2**-24,
        0.0,
        -0.0,
        2**-149,
        -(2**-149),
        math.nextafter(2**-150, 1.0),
        -MAX32,
        MAX32,
        -3.5,
        2**-126,
        1 / 3,
        -(1 + 3 * 2**-24),
        -1 / 7,
        10**10 + 7,
        -0.25,
    ]
    image = np.array(values).reshape(summary.image.shape)[:, ::-1, :, ::-1]
    assert not image.flags.c_contiguous
    return replace(summary, image=image)


def sampling(result: Any, **changes: float) -> Any:
    """Keep axes consistent with a changed declaration, isolating pitch limits."""
    settings = dict(result.resolved_settings)
    acquisition = dict(settings["acquisition"])
    acquisition.update(changes)
    settings["acquisition"] = tuple(acquisition.items())
    xy = acquisition["dxy_um"] / acquisition["lateral_zoom"]
    z = acquisition["dz_um"] / acquisition["axial_zoom"]
    return replace(
        result,
        resolved_settings=tuple(settings.items()),
        x_um=(np.arange(result.x_um.size) - result.x_um.size // 2) * xy,
        y_um=(np.arange(result.y_um.size) - result.y_um.size // 2) * xy,
        z_um=(np.arange(result.z_um.size) - result.z_um.size // 2) * z,
    )


def constrained_export(folder: Path) -> None:
    """Exercise real process limits only in a child. Restore them for coverage."""
    export = importlib.import_module("simrecon.fiji").export_reconstruction_imagej
    full = reconstruction("full")
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (8192, hard))
        # Uncompressed image data alone exceed the ceiling. A partial new file
        # is allowed. Cleanup and buffering strategy are intentionally free.
        output = folder / "limited.ome.tif"
        assert full.image.size * 4 > 8192
        with pytest.raises(OSError):
            export(output, full)
        if output.exists():
            assert output.stat().st_size <= 8192
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


if __name__ == "__main__":
    constrained_export(Path(sys.argv[1]))
    print("Observed constrained write failure")
