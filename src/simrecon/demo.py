"""Reconstruct the matched, noiseless CE08 simulation with `python -m simrecon.demo`."""

from hashlib import sha256
from importlib.resources import files
from io import BytesIO
from typing import Any

import numpy as np
from numpy.typing import NDArray

from . import declare_otf, reconstruct_workflow

_CASE = "ce08-matched-recovery-v1"
_ARCHIVE_SHA256 = "901397b68b28374dfe0404dd54ee808041d7bb0252dcd9e2de5c737268d255a5"
_ERROR_LIMIT = 0.035


def _open_example() -> np.lib.npyio.NpzFile:
    """Verify the frozen simulation, including the two comparison volumes."""
    data = files("simrecon").joinpath("demo_data.npz").read_bytes()
    if sha256(data).hexdigest() != _ARCHIVE_SHA256:
        raise ValueError("The installed demo_data.npz differs from the registered simulation.")
    return np.load(BytesIO(data), allow_pickle=False)


def load_example() -> tuple[
    NDArray[np.float32], dict[str, Any], NDArray[np.float64], NDArray[np.float64]
]:
    """Load fresh NumPy inputs and independent references for the matched simulation.

    Returns
    -------
    specimen : numpy.ndarray
        Differential counts in (time, direction, phase, z, y, x) order.
    settings : dict
        Keyword arguments for reconstruct_workflow or reconstruct_summary.
    truth, average : numpy.ndarray
        Signed source contrast and the conventional average of the same exposures.
        Both use the output (z, y, x) grid and the simulation's fixed unit scale.
    """
    with _open_example() as data:
        specimen = data["raw"]
        transfer = declare_otf(data["transfer"], layout="radial", dkr_cyc_um=0.125, dkz_cyc_um=0.25)
        truth, average = data["truth"], data["average"]

    optics = {"wavelength_nm": 500, "numerical_aperture": 0.125, "immersion_index": 1.33}
    settings = {
        "acquisition": {
            "acquisition_mode": "3d",
            "dxy_um": 1.0,
            "dz_um": 1.0,
            "lateral_zoom": 2,
            "axial_zoom": 1,
            "norders": 3,
            "phase_policy": "uniform",
            "background": 7.0,
            "flatfield_slope": np.full(specimen.shape[-2:], 2.0),
            "edge_pixels": 0,
            "equalize": False,
        },
        "exposure_background": np.full(specimen.shape[:4], 3.0),
        "optics": optics,
        "carrier": {
            "linespacing_um": 4.0,
            "phase_start_angle_rad": 0.0,
            "search_carriers": False,
            "fit_all_phases": True,
        },
        "filtering": {
            "wiener": 0.002,
            "suppress_singularities": False,
            "suppression_radius_bins": 0.0,
            "output_taper": "none",
        },
        "specimen_identity": {
            "id": _CASE,
            "intensity_unit": "calibrated-differential-detector-count",
        },
        "transfer": transfer,
        "transfer_identity": {
            "id": f"{_CASE}-matched-transfer",
            "intensity_unit": "dimensionless-transfer",
            "optics": optics.copy(),
        },
    }
    return specimen, settings, truth, average


def _relative_error(volume: NDArray[np.float64], truth: NDArray[np.float64]) -> float:
    """Compare the whole signed volume at the fixed simulation scale."""
    with np.errstate(over="ignore", invalid="ignore"):
        error = np.linalg.norm(volume - truth) / np.linalg.norm(truth)
    if not np.isfinite(error):
        raise ValueError("Nonfinite relative error in the simulation comparison.")
    return float(error)


def check_recovery(image: NDArray[np.float64]) -> float:
    """Return the relative Euclidean error against the installed simulation truth.

    Use only with this example's signed (time, z, y, x) image, without alignment,
    clipping or gain adjustment. The test covers no experimental resolution claim.

    Raises
    ------
    ValueError
        The image is outside the finite float64 domain, the global error exceeds
        3.5%, or the signed range does not extend below -0.5 and above 0.5.
    """
    if type(image) is not np.ndarray or image.dtype != np.float64 or image.shape != (1, 4, 16, 16):
        raise ValueError("Expected a plain float64 ndarray with shape (1, 4, 16, 16).")
    with _open_example() as data:
        error = _relative_error(image[0], data["truth"])
    if error > _ERROR_LIMIT:
        raise ValueError(f"Relative error {error} exceeds the simulation limit {_ERROR_LIMIT}.")
    if image.min() >= -0.5 or image.max() <= 0.5:
        raise ValueError("Expected signed contrast below -0.5 and above 0.5.")
    return error


def _main() -> None:
    """Run the public workflow and report both comparisons after recovery succeeds."""
    specimen, settings, truth, average = load_example()
    result = reconstruct_workflow(specimen, **settings)
    image = result.image
    error = check_recovery(image)
    average_error = _relative_error(average, truth)
    dx, dy, dz = (axis[1] - axis[0] for axis in (result.x_um, result.y_um, result.z_um))

    print(f"Matched noiseless simulation ({_CASE})")
    print(f"Signed image shape (time, z, y, x) = {image.shape}")
    print(f"Output pitch (x, y, z) = ({dx:g}, {dy:g}, {dz:g}) µm")
    print(f"Signed range = [{image.min():.4f}, {image.max():.4f}] {result.intensity_unit}")
    print(f"Relative L2 error vs independent truth = {error:.3%} (limit {_ERROR_LIMIT:.1%})")
    print(f"Same-exposure average relative L2 error = {average_error:.3%}")


if __name__ == "__main__":
    _main()
