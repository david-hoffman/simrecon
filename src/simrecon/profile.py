"""Versioned instrument settings for explicit, independent workflow calls."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from hashlib import sha256
from inspect import signature
from typing import Any

import numpy as np

from .optical_transfer import OpticalTransfer, PreparedOtf
from .workflow import config as _config
from .workflow.reconstruct import reconstruct_workflow
from .workflow.result import WorkflowError, WorkflowReconstruction
from .workflow.transfer import _CAL_DEFAULTS, _CAL_REQUIRED

__all__ = [
    "ProfileChoice",
    "ProfileRun",
    "dumps_profile",
    "loads_profile",
    "reconstruct_with_profile",
]

_PITCHES = ("dxy_um", "dz_um")


@dataclass(frozen=True, slots=True)
class ProfileChoice:
    """One resolved workflow setting and the origin of its value."""

    path: str
    value: Any
    unit: str
    source: str


@dataclass(frozen=True, slots=True)
class ProfileRun:
    """Full workflow output with normalized hardware and per-call choices."""

    workflow: WorkflowReconstruction
    profile_json: str
    profile_sha256: str
    choices: tuple[ProfileChoice, ...]
    overrides: tuple[str, ...]


def _keys(
    value: Any,
    name: str,
    required: tuple[str, ...],
    optional: Collection[str] = (),
    *,
    plain: bool = False,
) -> None:
    """Name missing and unexpected fields before the workflow checks their values."""
    if plain and type(value) is not dict:
        raise ValueError(f"{name} requires a plain dict")
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} requires a mapping")
    for key in value:
        if type(key) is not str or (key not in required and key not in optional):
            raise ValueError(f"Remove unknown key {key!r} from {name}")
    for key in required:
        if key not in value:
            raise ValueError(f"Supply {name}.{key}")


def _number(value: Any, name: str) -> float:
    """Normalize a plain JSON number without narrowing it to float32."""
    limit = _config._F32_MAX
    if type(value) not in (int, float) or not -limit <= value <= limit:
        raise ValueError(f"{name} requires a finite number within float32 magnitude")
    return float(value) or 0.0


def _normalize(profile: Any) -> dict[str, Any]:
    """Build an independent version-1 dict in the canonical field order."""
    _keys(profile, "profile", ("version", "optics", "sampling"), plain=True)
    if type(profile["version"]) is not int or profile["version"] != 1:
        raise ValueError("profile.version must be the integer 1")
    optics, sampling = profile["optics"], profile["sampling"]
    _keys(optics, "profile.optics", _config._OPTICS_KEYS, plain=True)
    _keys(sampling, "profile.sampling", _PITCHES, plain=True)

    wavelength = optics["wavelength_nm"]
    if type(wavelength) is not int or not 1 <= wavelength <= 32767:
        raise ValueError("optics.wavelength_nm must be an integer from 1 to 32767")
    index = _number(optics["immersion_index"], "optics.immersion_index")
    aperture = _number(optics["numerical_aperture"], "optics.numerical_aperture")
    if not 1 <= index <= 2:
        raise ValueError("optics.immersion_index must be between 1 and 2 inclusive")
    if not 0 < aperture <= index:
        raise ValueError("optics.numerical_aperture must be positive and at most immersion_index")
    xy = _number(sampling["dxy_um"], "sampling.dxy_um")
    z = _number(sampling["dz_um"], "sampling.dz_um")
    if xy <= 0:
        raise ValueError("sampling.dxy_um must be positive")
    if z < 0:
        raise ValueError("sampling.dz_um must be nonnegative")
    return {
        "version": 1,
        "optics": {
            "wavelength_nm": wavelength,
            "numerical_aperture": aperture,
            "immersion_index": index,
        },
        "sampling": {"dxy_um": xy, "dz_um": z},
    }


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject repeated decoded names instead of accepting the last occurrence."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Remove duplicate profile key {key!r}")
        result[key] = value
    return result


def loads_profile(text: str) -> dict[str, Any]:
    """Validate JSON text and return a fresh, normalized version-1 profile."""
    if not isinstance(text, str):
        raise ValueError("Supply profile JSON as text")
    try:
        profile = json.loads(text, object_pairs_hook=_unique)
    except RecursionError as error:
        raise ValueError("Profile JSON is nested too deeply for version 1") from error
    return _normalize(profile)


def _encode(normalized: dict[str, Any]) -> str:
    """Use a single UTF-8-ready JSON representation for persistence and identity."""
    return json.dumps(normalized, indent=2, allow_nan=False)


def dumps_profile(profile: dict[str, Any]) -> str:
    """Validate a version-1 dict and return deterministic, indented JSON text."""
    return _encode(_normalize(profile))


def _identity(value: Any, name: str, *, require_optics: bool = False) -> None:
    """Check keys of source declarations, including optional file metadata."""
    required = ("id", "intensity_unit")
    if require_optics:
        required += ("optics",)
    _keys(value, name, required, ("optics", "files"))
    if value.get("optics") is not None:
        _keys(value["optics"], name + ".optics", _config._OPTICS_KEYS)
    files = value.get("files", ())
    if type(files) in (list, tuple):
        for i, file in enumerate(files):
            _keys(file, f"{name}.files[{i}]", ("name", "bytes", "sha256", "role"))


def _workflow_arguments(
    specimen: np.ndarray, profile: dict[str, Any], run: dict[str, Any]
) -> dict[str, Any]:
    """Check the call structure and supply only the five instrument settings."""
    if "optics" in run:
        raise ValueError("Remove run optics and set the instrument values in profile.optics")
    arguments = {**run, "optics": profile["optics"]}
    try:
        signature(reconstruct_workflow).bind(specimen, **arguments)
    except TypeError as error:
        raise ValueError(f"Check workflow arguments: {error}") from error
    acquisition = run["acquisition"]
    if not isinstance(acquisition, Mapping):
        raise ValueError("Supply acquisition as a mapping")
    for key in _PITCHES:
        if key in acquisition:
            raise ValueError(f"Remove acquisition.{key} and set profile.sampling.{key}")
    arguments["acquisition"] = {**acquisition, **profile["sampling"]}
    _keys(
        arguments["acquisition"],
        "acquisition",
        _config._ACQUISITION_REQUIRED,
        _config._ACQUISITION_DEFAULTS,
    )
    _keys(run["carrier"], "carrier", ("linespacing_um",), _config._CARRIER_DEFAULTS)
    _keys(run["filtering"], "filtering", ("wiener",), _config._FILTER_DEFAULTS)
    _identity(run["specimen_identity"], "specimen_identity")

    calibration, transfer = run.get("calibration"), run.get("transfer")
    identity = run.get("transfer_identity")
    if (calibration is None) == (transfer is None):
        raise ValueError("Supply exactly one of calibration or transfer for this run")
    if calibration is not None:
        if identity is not None:
            raise ValueError("Remove transfer_identity when using raw calibration")
        _keys(calibration, "calibration", ("raw", "settings", "identity"))
        _keys(calibration["settings"], "calibration.settings", _CAL_REQUIRED, _CAL_DEFAULTS)
        _identity(calibration["identity"], "calibration.identity")
    else:
        if identity is None:
            raise ValueError(
                "Supply transfer_identity with id and intensity_unit for this transfer"
            )
        _identity(identity, "transfer_identity", require_optics=type(transfer) is OpticalTransfer)
        if isinstance(transfer, Mapping):
            _keys(
                transfer,
                "transfer",
                ("kind", "layout", "samples", "dkr_cyc_um", "dkz_cyc_um", "order_encoding"),
            )
        elif type(transfer) not in (OpticalTransfer, PreparedOtf):
            raise ValueError(
                "Supply a PreparedOtf, OpticalTransfer or decoded sections as transfer"
            )
    return arguments


def _unit(key: str) -> str:
    """Label physical quantities, counts, indices and unitless settings."""
    if key.endswith("_um"):
        return "µm"
    if key.endswith("_nm"):
        return "nm"
    if key.endswith("_rad"):
        return "rad"
    if key.endswith("_bins") or key == "fix_radial_from":
        return "bins"
    if key in ("background", "background_counts"):
        return "counts"
    if key in (
        "acquisition_mode",
        "phase_policy",
        "storage_order",
        "plane_policy",
        "output_taper",
        "background_policy",
        "header_timestamp_unit",
    ):
        return "label"
    return {"norders": "orders", "edge_pixels": "px"}.get(key, "1")


def _choices(workflow: WorkflowReconstruction, run: dict[str, Any]) -> Iterator[ProfileChoice]:
    """Pair the workflow's own immutable settings with explicit argument presence."""
    settings = dict(workflow.resolved_settings)
    for group, defaults in (
        ("acquisition", _config._ACQUISITION_DEFAULTS),
        ("optics", {}),
        ("carrier", _config._CARRIER_DEFAULTS),
        ("filtering", _config._FILTER_DEFAULTS),
    ):
        for key, value in settings[group]:
            if group == "optics" or key in _PITCHES:
                source = "profile"
            elif key in defaults:
                source = "override" if key in run[group] else "default"
            else:
                source = "run"
            yield ProfileChoice(f"{group}.{key}", value, _unit(key), source)
    for key in ("plane_policy", "header_timestamp_unit"):
        source = "override" if key in run else "default"
        yield ProfileChoice(key, settings[key], _unit(key), source)
    if workflow.calibration is not None:
        calibration = run.get("calibration")
        for key, value in workflow.calibration.resolved_settings:
            if calibration is None:
                source = "prepared"
            elif key == "background_policy":
                source = "derived"
            elif key in _CAL_DEFAULTS:
                source = "override" if key in calibration["settings"] else "default"
            else:
                source = "run"
            yield ProfileChoice(f"calibration.settings.{key}", value, _unit(key), source)


def reconstruct_with_profile(
    specimen: np.ndarray, *, profile: dict[str, Any], **run: Any
) -> ProfileRun:
    """Run the full workflow using profile optics and specimen pitches.

    Supply the remaining reconstruct_workflow arguments for this call, including
    exactly one calibration or transfer source and its identity. The profile
    supplies no bead settings. Invalid declarations raise ValueError. Scientific
    failures propagate as WorkflowError with their original context.
    """
    normalized = _normalize(profile)
    arguments = _workflow_arguments(specimen, normalized, run)
    try:
        workflow = reconstruct_workflow(specimen, **arguments)
    except WorkflowError as error:
        # The workflow owns the comparisons, including embedded PreparedOtf optics.
        if error.code != "workflow_metadata" or "optics" not in error.message:
            raise
        raise ValueError(
            f"{error}. Check profile.optics against the specimen and select a calibration "
            "or transfer measured with matching optics. Changing an identity cannot "
            "change the optics of a PreparedOtf."
        ) from error
    text = _encode(normalized)
    choices = tuple(_choices(workflow, run))
    return ProfileRun(
        workflow=workflow,
        profile_json=text,
        profile_sha256=sha256(text.encode("utf-8")).hexdigest(),
        choices=choices,
        overrides=tuple(choice.path for choice in choices if choice.source == "override"),
    )
