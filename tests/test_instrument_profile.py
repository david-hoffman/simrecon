"""Reusable hardware declarations and the real CE07 workflow, PROFILE139."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
import math
from collections import UserDict
from typing import Any

import numpy as np
import pytest

import simrecon
from c_workflow_oracle import (
    ACQ_DEFAULTS,
    BEAD_DEFAULTS,
    CARRIER_DEFAULTS,
    FILTER_DEFAULTS,
    b3_cases,
    bead_fixture,
    patterned_case,
)
from c_workflow_support import keywords, snapshot_input
from reconstruction_summary_fixture import (
    analytical_case,
    analytical_expected,
    identity,
    scenario,
)


def api() -> Any:
    return importlib.import_module("simrecon.profile")


def instrument() -> dict[str, Any]:
    return {
        "version": 1,
        "optics": {"wavelength_nm": 500, "numerical_aperture": 0.125, "immersion_index": 1.33},
        "sampling": {"dxy_um": 1.0, "dz_um": 1.0},
    }


def test_normalized_json_is_portable_and_independent() -> None:
    profiles = api()
    for name in ("dumps_profile", "loads_profile", "reconstruct_with_profile", "ProfileRun"):
        assert hasattr(profiles, name) and not hasattr(simrecon, name)
    # Reorder both levels and spell an integral pitch and negative zero differently.
    source = {
        "sampling": {"dz_um": -0.0, "dxy_um": 1},
        "optics": dict(reversed(instrument()["optics"].items())),
        "version": 1,
    }
    expected = instrument()
    expected["sampling"]["dz_um"] = 0.0
    before = snapshot_input(source)
    text = profiles.dumps_profile(source)
    assert snapshot_input(source) == before
    assert isinstance(text, str) and any(line.startswith((" ", "\t")) for line in text.splitlines())
    assert json.loads(text) == expected
    assert text == profiles.dumps_profile(expected)
    parsed = profiles.loads_profile(" \n" + json.dumps(source) + "\t")
    again = profiles.loads_profile(text)
    assert snapshot_input(parsed) == snapshot_input(again) == snapshot_input(expected)
    parsed["sampling"]["dxy_um"] = 4
    parsed["optics"]["wavelength_nm"] = 600
    assert again == expected == profiles.loads_profile(text)
    assert profiles.dumps_profile(parsed) != text


MAX32 = float.fromhex("0x1.fffffep127")


@pytest.mark.parametrize(
    "wavelength,na,index,xy,z",
    [
        (1, 2, 2, 2**53 + 1, MAX32),
        (32767, 1, 1, 5e-324, 0),
        (510, 0.12345678901234567, 1.3333333333333333, 0.10987654321, 1.0000000000000002),
    ],
)
def test_binary64_not_quantized_to_single_precision(
    wavelength: int, na: float, index: float, xy: float, z: float
) -> None:
    value = {
        "version": 1,
        "optics": dict(wavelength_nm=wavelength, numerical_aperture=na, immersion_index=index),
        "sampling": dict(dxy_um=xy, dz_um=z),
    }
    profiles = api()
    expected = {
        "version": 1,
        "optics": dict(
            wavelength_nm=wavelength, numerical_aperture=float(na), immersion_index=float(index)
        ),
        "sampling": dict(dxy_um=float(xy), dz_um=float(z)),
    }
    for text in (json.dumps(value), profiles.dumps_profile(value)):
        parsed = profiles.loads_profile(text)
        assert type(parsed) is type(parsed["optics"]) is type(parsed["sampling"]) is dict
        assert snapshot_input(parsed) == snapshot_input(expected)


_DROP = object()


def change(mapping: dict[str, Any], path: str, value: Any) -> None:
    *parents, key = path.split(".")
    for parent in parents:
        mapping = mapping[parent]
    if value is _DROP:
        del mapping[key]
    else:
        mapping[key] = value


@pytest.mark.parametrize(
    "path,value",
    [
        ("version", _DROP),
        ("version", True),
        ("version", 1.0),
        ("version", 2),
        ("optics", []),
        ("sampling", _DROP),
        ("optics.wavelength_nm", _DROP),
        ("optics.wavelength_nm", True),
        ("optics.wavelength_nm", 500.0),
        ("optics.wavelength_nm", 0),
        ("optics.wavelength_nm", 32768),
        ("optics.immersion_index", 0.99),
        ("optics.immersion_index", 2.01),
        ("optics.numerical_aperture", 0),
        ("optics.numerical_aperture", 1.34),
        ("optics.numerical_aperture", "0.125"),
        ("sampling.dz_um", _DROP),
        ("sampling.dz_um", -1),
        ("sampling.dz_um", None),
        ("sampling.dxy_um", False),
        ("sampling.dxy_um", 0),
        ("sampling.dxy_um", math.nextafter(MAX32, math.inf)),
        ("sampling.dxy_um", 10**500),
        ("sampling.dxy_um", [1]),
        ("filtering", {"wiener": 0.5}),
        ("calibration", {"path": "beads.dat"}),
        ("optics.filename", "sample.dat"),
        ("sampling.dxy_nm", 1000),
    ],
)
def test_both_profile_boundaries_reject_invalid_fields(path: str, value: Any) -> None:
    profiles = api()
    bad = instrument()
    change(bad, path, value)
    for operation, data in (
        (profiles.dumps_profile, bad),
        (profiles.loads_profile, json.dumps(bad)),
    ):
        with pytest.raises(ValueError, match=rf"(?i){path.split('.')[-1]}"):
            operation(data)


def test_in_memory_profile_requires_plain_python_types() -> None:
    profiles = api()
    for value in (None, [instrument()], UserDict(instrument()), json.dumps(instrument())):
        with pytest.raises(ValueError):
            profiles.dumps_profile(value)
    for field, invalid in (
        ("sampling", UserDict(instrument()["sampling"])),
        ("version", np.int64(1)),
        ("optics.wavelength_nm", np.int32(500)),
        ("optics.numerical_aperture", np.float64(0.125)),
        ("sampling.dxy_um", np.array(1.0)),
        ("sampling.dz_um", math.nan),
        ("sampling.dz_um", math.inf),
    ):
        value = instrument()
        change(value, field, invalid)
        with pytest.raises(ValueError, match=rf"(?i){field.split('.')[-1]}"):
            profiles.dumps_profile(value)
    with pytest.raises(ValueError):
        profiles.dumps_profile({**instrument(), 1: 1})


def test_json_requires_text_and_unique_decoded_keys_at_all_depths() -> None:
    profiles = api()
    text = json.dumps(instrument())
    invalid = [text.encode(), instrument(), "null", "[1]", text[:-1], text + " extra"]
    for token in ("NaN", "Infinity", "-Infinity", "1e999"):
        invalid.append(text.replace("0.125", token))
    for data in invalid:
        with pytest.raises(ValueError):
            profiles.loads_profile(data)
    for name, duplicate in (
        ("version", '"version": 1, '),
        ("wavelength_nm", '"wavelength_nm": 510, '),
        ("dz_um", r'"dz_\u0075m": 1, '),
    ):
        repeated = text.replace(f'"{name}":', duplicate + f'"{name}":')
        with pytest.raises(ValueError, match=rf"(?i){name}"):
            profiles.loads_profile(repeated)


def split(direct: dict[str, Any]) -> dict[str, Any]:
    """Remove only the five hardware values from a complete direct call."""
    args = dict(direct, acquisition=direct["acquisition"].copy())
    sampling = {name: args["acquisition"].pop(name) for name in ("dxy_um", "dz_um")}
    args["profile"] = dict(version=1, optics=args.pop("optics").copy(), sampling=sampling)
    return args


def invoke(args: dict[str, Any]) -> Any:
    call = api().reconstruct_with_profile
    run = args.copy()
    specimen = run.pop("specimen")
    before = snapshot_input(args)
    try:
        return call(specimen, **run)
    finally:
        assert snapshot_input(args) == before


def same_workflow(actual: Any, direct: Any) -> None:
    """Compare the same computation in this process, including stage records and labels."""
    assert type(actual) is type(direct)
    if isinstance(direct, np.ndarray):
        assert actual.flags.writeable == direct.flags.writeable
        assert actual.shape == direct.shape and actual.dtype == direct.dtype
        assert actual.tobytes() == direct.tobytes()
    elif dataclasses.is_dataclass(direct) and not isinstance(direct, type):
        for field in dataclasses.fields(direct):
            same_workflow(getattr(actual, field.name), getattr(direct, field.name))
    elif isinstance(direct, tuple):
        for left, right in zip(actual, direct, strict=True):
            same_workflow(left, right)
    else:
        assert actual == direct


def check_value(choice: Any, resolved: Any, supplied: Any) -> None:
    """Allow immutable map values or references to the matching CE07 input identity."""
    value = choice.value
    if isinstance(supplied, np.ndarray):
        expected = identity(supplied, choice.path)
        if isinstance(value, str):
            assert choice.path in value or expected[3] in value
            return
        if hasattr(value, "sha256"):
            assert (value.name, value.shape, value.dtype, value.sha256) == expected
            return
        if isinstance(value, tuple) and value == expected:
            return
    same_workflow(value, resolved)


def check_choices(result: Any, args: dict[str, Any], direct: Any) -> None:
    """Determine source by input presence, independently of the resolved value."""
    assert isinstance(result.choices, tuple) and isinstance(result.overrides, tuple)
    records = {choice.path: choice for choice in result.choices}
    assert len(records) == len(result.choices)
    settings = dict(direct.resolved_settings)
    expected_overrides: set[str] = set()

    def check(path: str, value: Any, source: str, supplied: Any = None) -> None:
        choice = records[path]
        assert choice.source == source, path
        if source == "override":
            expected_overrides.add(path)
        assert isinstance(choice.unit, str) and choice.unit.strip()
        key = path.rsplit(".", 1)[-1]
        if key.endswith("_um"):
            assert choice.unit == "µm"
        elif key.endswith("_nm"):
            assert choice.unit == "nm"
        elif key.endswith("_rad"):
            assert choice.unit == "rad"
        elif key in ("numerical_aperture", "immersion_index"):
            assert choice.unit == "1"
        check_value(choice, value, supplied)

    for group, optional in (
        ("acquisition", ACQ_DEFAULTS),
        ("optics", {}),
        ("carrier", CARRIER_DEFAULTS),
        ("filtering", FILTER_DEFAULTS),
    ):
        given = args.get(group, {})
        for key, value in settings[group]:
            if group == "optics" or key in ("dxy_um", "dz_um"):
                source = "profile"
            elif key in optional:
                source = "override" if key in given else "default"
            else:
                source = "run"
            check(f"{group}.{key}", value, source, given.get(key))
    for key in ("plane_policy", "header_timestamp_unit"):
        check(key, settings[key], "override" if key in args else "default")
    if direct.calibration is not None:
        calibration = args.get("calibration")
        bead = {} if calibration is None else calibration["settings"]
        for key, value in direct.calibration.resolved_settings:
            if calibration is None:
                source = "prepared"
            elif key == "background_policy":
                source = "derived"
            elif key in BEAD_DEFAULTS:
                source = "override" if key in bead else "default"
            else:
                source = "run"
            check(f"calibration.settings.{key}", value, source, bead.get(key))
    assert set(result.overrides) == expected_overrides
    assert len(result.overrides) == len(expected_overrides)
    with pytest.raises((AttributeError, TypeError)):
        records["acquisition.dxy_um"].value = 99


def check_run(args: dict[str, Any], direct: Any) -> Any:
    result = invoke(args)
    assert isinstance(result, api().ProfileRun)
    text = api().dumps_profile(args["profile"])
    assert result.profile_json == text
    assert json.loads(text) == args["profile"]
    assert result.profile_sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest()
    same_workflow(result.workflow, direct)
    check_choices(result, args, direct)
    return result


def test_declared_complex_transfer_retains_signed_closed_form() -> None:
    inputs = scenario("signed")
    result = check_run(split(inputs), simrecon.reconstruct_workflow(**inputs))
    # CE07 §9.1 complex table. Both overlap operands negate, so their regression
    # factor is unchanged while the assembled image negates. Same RM84 bounds.
    image, modulation = analytical_expected(True)
    np.testing.assert_allclose(result.workflow.image, -image, rtol=0, atol=2**-38)
    np.testing.assert_allclose(
        result.workflow.parameters.raw_modulation, modulation, rtol=0, atol=2**-42
    )


def test_explicit_defaults_and_none_are_overrides_even_when_output_is_unchanged() -> None:
    runs = []
    for name, case in b3_cases().items():
        direct: dict[str, Any] = dict(specimen=case.raw, **keywords(case))
        if name == "b3-explicit-defaults":
            direct["carrier"]["angles_rad"] = None
            direct.update(plane_policy="native", header_timestamp_unit=None)
        runs.append(check_run(split(direct), simrecon.reconstruct_workflow(**direct)))
    omitted, explicit = runs
    assert omitted.overrides == ()
    assert "carrier.angles_rad" in explicit.overrides
    assert "carrier.search_carriers" in explicit.overrides
    assert omitted.profile_sha256 == explicit.profile_sha256
    same_workflow(omitted.workflow, explicit.workflow)
    # Mutable stage arrays still belong to each distinct workflow.
    omitted.workflow.bands.quadratures.fill(0)
    assert explicit.workflow.bands.quadratures.any()


def raw_example() -> dict[str, Any]:
    case = patterned_case(times=1, directions=1)
    case.bead = bead_fixture(z=2, phases=5)
    args = keywords(case, selection="raw-beads")
    args["calibration"]["settings"].update(origin_fit_bins=None)
    args["acquisition"].update(
        background=np.full((10, 10), 3.0), flatfield_slope=np.full((10, 10), 1.1)
    )
    return dict(specimen=case.raw, **args)


def test_one_profile_two_specimens_and_independent_bead_sampling() -> None:
    direct = raw_example()
    first = split(direct)
    profile = first["profile"]
    raw_expected = simrecon.reconstruct_workflow(**direct)
    raw = check_run(first, raw_expected)
    assert profile["sampling"] == {"dxy_um": 1.0, "dz_um": 1.0}
    bead = dict(raw.workflow.calibration.resolved_settings)
    assert (bead["dxy_um"], bead["dz_um"], bead["linespacing_um"]) == (0.25, 0.75, 3.0)

    # Upstream empirical transfer carries its own matching optics. Its identity
    # may omit optics and has to be declared again for this second specimen.
    second = dict(
        first,
        specimen=-first["specimen"],
        specimen_identity=dict(first["specimen_identity"], id="second"),
        filtering=dict(first["filtering"], wiener=0.7),
        transfer=raw.workflow.calibration,
        transfer_identity=dict(id="first-bead", intensity_unit="dimensionless-transfer"),
    )
    del second["calibration"]
    expected = simrecon.reconstruct_workflow(
        second["specimen"],
        acquisition=direct["acquisition"],
        optics=direct["optics"],
        specimen_identity=second["specimen_identity"],
        carrier=second["carrier"],
        filtering=second["filtering"],
        transfer=raw_expected.calibration,
        transfer_identity=second["transfer_identity"],
    )
    reused = check_run(second, expected)
    # CE07 also accepts an explicit absent source and general run mappings.
    check_run(dict(second, calibration=None, acquisition=UserDict(second["acquisition"])), expected)
    assert reused.profile_sha256 == raw.profile_sha256
    assert not np.shares_memory(reused.workflow.transfer.samples, raw.workflow.transfer.samples)
    assert not np.array_equal(reused.workflow.image, raw.workflow.image)
    same_workflow(raw.workflow, raw_expected)

    # Mutating caller-owned settings and counts cannot rewrite prior records.
    second["transfer_identity"]["id"] = "changed"
    first["calibration"]["settings"]["dxy_um"] = 99
    first["calibration"]["raw"].fill(0)
    first["acquisition"]["background"].fill(-100)
    first["specimen"].fill(0)
    profile["optics"].clear()
    assert json.loads(raw.profile_json)["optics"] == direct["optics"]
    same_workflow(raw.workflow, raw_expected)
    same_workflow(reused.workflow, expected)
    check_choices(raw, split(raw_example()), raw_expected)


def test_undeclared_axial_pitch_in_literal_2d_stack_and_custom_clock() -> None:
    direct = scenario("literal-z")
    direct["calibration"] = None
    direct["acquisition"]["dz_um"] = 0.0
    direct["header_timestamps"] = np.arange(np.prod(direct["specimen"].shape[:4]))
    direct["header_timestamp_unit"] = " ticks "
    check_run(split(direct), simrecon.reconstruct_workflow(**direct))


def test_new_hardware_and_decoded_transfer_sections() -> None:
    direct = scenario("signed")
    direct["acquisition"].update(dxy_um=0.8, dz_um=1.2)
    direct["optics"].update(wavelength_nm=525, numerical_aperture=0.75, immersion_index=1.33)
    table = direct["transfer"]
    direct["transfer"] = dict(
        kind="decoded-sections",
        layout="radial",
        samples=table.samples.copy(),
        dkr_cyc_um=table.dkr_cyc_um,
        dkz_cyc_um=table.dkz_cyc_um,
        order_encoding="combined-orders",
    )
    del direct["transfer_identity"]["optics"]
    check_run(split(direct), simrecon.reconstruct_workflow(**direct))


@pytest.mark.parametrize(
    "path,value,field",
    [
        ("profile", "profile.json", "profile"),
        ("profile.version", 2, "version"),
        ("profile.sampling.dz_um", 0, "dz_um"),
        ("optics", dict(wavelength_nm=500, numerical_aperture=1.0, immersion_index=1.0), "optics"),
        ("optics", {"wavelength_nm": 510}, "optics"),
        ("acquisition.dxy_um", 1.0, "dxy_um"),
        ("acquisition.dz_um", 1.0, "dz_um"),
        ("acquisition.dxy_um", 0.5, "dxy_um"),
        ("acquisition", _DROP, "acquisition"),
        ("carrier", _DROP, "carrier"),
        ("filtering", 1, "filtering"),
        ("specimen_identity", _DROP, "specimen_identity"),
        ("acquisition.phase_policy", _DROP, "phase_policy"),
        ("carrier.linespacing_um", _DROP, "linespacing_um"),
        ("filtering.wiener", _DROP, "wiener"),
        ("filename", "sample.dat", "filename"),
        ("acquisition.dz_nm", 100, "dz_nm"),
        ("carrier.search", True, "search"),
        ("filtering.wienner", 0.3, "wienner"),
        ("specimen_identity.id", _DROP, "id"),
        ("transfer_identity", _DROP, "transfer_identity"),
        ("transfer_identity.optics", _DROP, "optics"),
        ("transfer_identity.optics.immersion_index", _DROP, "immersion_index"),
        ("transfer_identity.optics.wavelength_nm", 510, "optics|wavelength"),
    ],
)
def test_run_requires_unambiguous_fields(path: str, value: Any, field: str) -> None:
    args = split(analytical_case())
    change(args, path, value)
    with pytest.raises(ValueError, match=rf"(?i){field}"):
        invoke(args)


@pytest.mark.parametrize(
    "path,value,field",
    [
        ("calibration", _DROP, "calibration|transfer"),
        ("calibration.raw", _DROP, "raw"),
        ("calibration.identity", _DROP, "identity"),
        ("calibration.settings", _DROP, "settings"),
        ("calibration.settings.dxy_um", _DROP, "dxy_um"),
        ("calibration.settings.dz_um", _DROP, "dz_um"),
        ("calibration.settings.linespacing_um", _DROP, "linespacing_um"),
        ("calibration.settings.wavelength_nm", _DROP, "wavelength_nm"),
        ("calibration.settings.numerical_aperture", _DROP, "numerical_aperture"),
        ("calibration.settings.immersion_index", _DROP, "immersion_index"),
        ("calibration.settings.spacing", 1, "spacing"),
        ("calibration.settings.numerical_aperture", 0.9, "optics|aperture"),
        ("calibration.identity.optics", instrument()["optics"], "optics|aperture|index"),
        (
            "transfer_identity",
            dict(id="table", intensity_unit="dimensionless-transfer"),
            "transfer",
        ),
    ],
)
def test_bead_declaration_is_required_and_independent(path: str, value: Any, field: str) -> None:
    args = split(raw_example())
    change(args, path, value)
    with pytest.raises(ValueError, match=rf"(?i){field}"):
        invoke(args)


def test_cannot_silently_choose_a_source_or_relabel_a_prepared_otf() -> None:
    args = split(raw_example())
    table = keywords(patterned_case(times=1, directions=1))
    args.update(transfer=table["transfer"], transfer_identity=table["transfer_identity"])
    with pytest.raises(ValueError, match="(?i)calibration|transfer"):
        invoke(args)
    bead = args.pop("calibration")
    args["transfer"] = simrecon.prepare_bead_otf(bead["raw"], **bead["settings"])
    del args["transfer_identity"]
    with pytest.raises(ValueError, match="(?i)transfer_identity"):
        invoke(args)
    args["profile"]["optics"]["wavelength_nm"] = 525
    args["transfer_identity"] = dict(
        id="relabelled", intensity_unit="dimensionless-transfer", optics=args["profile"]["optics"]
    )
    with pytest.raises(ValueError, match="(?i)optics|wavelength"):
        invoke(args)


@pytest.mark.parametrize(
    "fault,code", [("shape", "workflow_input"), ("zero", "workflow_operation")]
)
def test_real_scientific_errors_retain_their_context(fault: str, code: str) -> None:
    direct = analytical_case()
    if fault == "shape":
        direct["specimen"] = direct["specimen"][..., :-1]
    else:
        direct["specimen"].fill(0)
    with pytest.raises(simrecon.WorkflowError) as original:
        simrecon.reconstruct_workflow(**direct)
    with pytest.raises(simrecon.WorkflowError) as wrapped:
        invoke(split(direct))
    assert original.value.code == wrapped.value.code == code
    for key in ("stage", "time_index", "direction_index"):
        assert getattr(original.value, key) == getattr(wrapped.value, key)
    assert type(original.value.__cause__) is type(wrapped.value.__cause__)
