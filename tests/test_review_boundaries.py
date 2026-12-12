"""Public input, failure context and file boundaries for the review corrections."""

from __future__ import annotations

import builtins
import io
import os
import re
import struct
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import Any, cast, get_type_hints

import numpy as np
import pytest

import simrecon as sr
from c_acquisition_fixture import options, raw_pattern
from c_estimation_fixture import OPTICS, controlled_bands, unit_transfer
from c_preparation_fixture import options as preparation_options
from c_workflow_oracle import array_digest, constant_case, observe
from c_workflow_support import assert_scientific, keywords, run
from mrc_fixture_conversion import config, fixture, plane
from single_known_fixture import call as single
from single_known_fixture import declare, known_options
from single_known_fixture import transfer as single_transfer
from test_c_otf import bead, finite_observer, settings
from test_c_workflow_records import declare_selected
from test_mrc_conversion_keys import key_context


@pytest.mark.parametrize("field", ["samples", "dkr_cyc_um", "dkz_cyc_um"])
def test_half_precision_radial_declaration(field: str) -> None:
    declaration: dict[str, Any] = dict(
        samples=np.ones((1, 2, 1)), layout="radial", dkr_cyc_um=1.0, dkz_cyc_um=1.0
    )
    declaration[field] = np.float16(declaration[field])
    transfer = sr.declare_otf(**declaration)
    assert transfer.samples.dtype == np.complex128
    np.testing.assert_array_equal(transfer.samples, np.ones((1, 2, 1)))
    assert transfer.dkr_cyc_um == transfer.dkz_cyc_um == 1.0


def test_half_precision_axial_query_increment() -> None:
    transfer = sr.declare_otf(
        np.array([[[0, 1], [0, 1]]]), layout="radial", dkr_cyc_um=1.0, dkz_cyc_um=1.0
    )
    # Both radial neighbours linearly interpolate the same unit axial ramp.
    step = cast(Any, np.float16(0.5))
    assert sr.sample_otf(transfer, 0.5, 0, 1, dkz_cyc_um=step).item() == 0.5


def test_half_precision_square_3d_bead() -> None:
    # CE03's independent dense sums and propagated bounds for these exact counts.
    raw = bead()
    native = raw.astype(np.float16)
    np.testing.assert_array_equal(native, raw)
    expected = finite_observer(raw, settings())
    actual = sr.prepare_bead_otf(native, **settings())
    assert actual.transfer.samples.dtype == np.complex128
    np.testing.assert_allclose(
        actual.transfer.samples, expected["samples"], rtol=0, atol=expected["budget"]
    )


def test_half_precision_decoded_sections_through_reconstruction() -> None:
    case = constant_case()
    expected = observe(case)
    samples = np.ones((2, 8, 2), dtype=np.float16)
    original = array_digest(samples)
    declaration = dict(
        kind="decoded-sections",
        layout="radial",
        samples=samples,
        dkr_cyc_um=0.25,
        dkz_cyc_um=0.5,
        order_encoding="combined-orders",
    )
    result = run(case, overrides={"transfer": declaration})
    assert_scientific(case, result, expected)
    np.testing.assert_array_equal(result.transfer.samples, case.table.samples)
    identity = next(i for i in result.input_identities if i.name == "transfer.samples")
    assert (identity.shape, identity.dtype, identity.sha256) == original


def test_radial_increment_keeps_the_last_interior_stencil_in_binary64() -> None:
    table = sr.declare_otf(np.array([[[0], [1]]]), layout="radial", dkr_cyc_um=1.0, dkz_cyc_um=1.0)
    # r is exactly binary64, yet rounds to the unsafe endpoint in binary32.
    # With unit steps and a zero-to-one ramp the bilinear result is r exactly.
    r = 1 - 2**-30
    for transfer in (table, replace(table, dkr_cyc_um=np.float32(1))):
        value = sr.sample_otf(transfer, r, 0, 0, dkz_cyc_um=1.0)
        assert value.shape == () and value.dtype == np.complex128
        assert value.item() == r


def test_axial_increment_keeps_the_last_interior_stencil_in_binary64() -> None:
    table = sr.declare_otf(np.ones((1, 2, 1)), layout="radial", dkr_cyc_um=1.0, dkz_cyc_um=1.0)
    # t is just below 1. With K=1 both axial vertices wrap to sample 0.
    # Rounding t up to 1 would select an out-of-allocation vertex instead.
    for transfer in (table, replace(table, dkz_cyc_um=np.float32(1))):
        value = sr.sample_otf(transfer, 0, 0, 1, dkz_cyc_um=1 - 2**-30)
        assert value.shape == () and value.dtype == np.complex128
        assert value.item() == 1


@pytest.mark.parametrize("consumer", ["estimate", "reconstruct"])
def test_prepared_bands_require_positive_backing_noise(consumer: str) -> None:
    bands = controlled_bands(orders=2)
    transfer = unit_transfer()
    carriers = np.zeros((1, 2))

    def consume(noise: np.ndarray) -> np.ndarray:
        supplied = replace(bands, noise_variance_factors=noise)
        if consumer == "estimate":
            return sr.estimate_parameters(
                supplied,
                transfer,
                initial_carriers_cyc_um=carriers,
                search_carriers=False,
                **OPTICS,
            ).modulation
        return sr.reconstruct_known(
            supplied,
            transfer,
            carriers_cyc_um=carriers,
            modulation=np.ones((1, 1)),
            wiener=1.0,
            suppress_singularities=False,
            output_taper="none",
            **OPTICS,
        ).image

    positive = np.ma.array([[1.0, 2.0]], mask=False)
    assert np.isfinite(consume(positive)).all()
    invalid = np.ma.array([[1.0, -2.0]], mask=[[False, True]])
    assert np.asarray(invalid)[0, 1] < 0
    error = sr.ParameterEstimationError if consumer == "estimate" else sr.ReconstructionError
    with pytest.raises(error, match="(?i)noise|variance"):
        consume(invalid)


@pytest.mark.parametrize("field", ["background", "flatfield_slope"])
def test_first_sentinel_cannot_hide_nonfinite_camera_map(field: str) -> None:
    raw = raw_pattern(p=5, z=2, y=2, x=4)
    raw[0, 0, 0, 0, -1, -1] = -1
    camera = np.ma.array(np.ones((2, 4)), mask=False)
    kwargs = preparation_options(**{field: camera})
    assert sr.prepare_bands(raw, **kwargs).sentinel_frames == ((0, 0, 0, 0),)
    camera.data[-1, -1] = np.nan
    cast(np.ndarray, camera.mask)[-1, -1] = True
    assert np.isnan(np.asarray(camera)[-1, -1])
    assert np.ma.is_masked(camera[-1, -1])
    with pytest.raises(sr.SimreconError, match="(?i)background|slope|flatfield|map|finite"):
        sr.prepare_bands(raw, **kwargs)


@pytest.mark.parametrize("field", ["norders", "dxy_um"])
def test_acquisition_rejects_duration_as_count_or_pitch(field: str) -> None:
    raw = raw_pattern()
    control = options(**{field: np.int64(1)})
    assert np.isfinite(sr.prepare_acquisition_bands(raw, **control).quadratures).all()
    with pytest.raises(sr.AcquisitionModeError, match=".+"):
        sr.prepare_acquisition_bands(raw, **options(**{field: np.timedelta64(1, "ns")}))


@pytest.mark.parametrize("field", ["dxy_um", "lateral_zoom"])
def test_acquisition_scalar_uses_actual_precision(field: str) -> None:
    raw = raw_pattern()
    ordinary = sr.prepare_acquisition_bands(raw, **options(**{field: np.float64(1)}))
    wide = np.finfo(np.longdouble)
    unit = np.longdouble(1)
    if (wide.nmant, wide.maxexp, wide.minexp) == (52, 1024, -1022):
        alias = sr.prepare_acquisition_bands(raw, **options(**{field: unit}))
        np.testing.assert_array_equal(alias.quadratures, ordinary.quadratures)
    else:
        with pytest.raises(sr.AcquisitionModeError, match=".+"):
            sr.prepare_acquisition_bands(raw, **options(**{field: unit}))


def test_lateral_zoom_rejects_inexact_value_before_conversion() -> None:
    # On extended platforms this rounds to 1 in binary64. On binary64 aliases
    # the next representable value still lies strictly between binary32 steps.
    unit = np.longdouble(1)
    zoom = np.nextafter(unit, np.longdouble(2))
    assert zoom > unit and np.float32(zoom) == 1
    with pytest.raises(sr.AcquisitionModeError, match=".+"):
        sr.prepare_acquisition_bands(raw_pattern(), **options(lateral_zoom=zoom))


@pytest.mark.parametrize("field", ["channel_index", "axial_zoom", "dxy_um"])
def test_workflow_rejects_duration_as_index_count_or_pitch(field: str) -> None:
    case = constant_case()
    specimen = declare_selected(case, channels=2)
    kwargs = keywords(case)
    kwargs["channel_index"] = np.int64(1)
    target = kwargs if field == "channel_index" else kwargs["acquisition"]
    target[field] = np.int64(1)
    control = sr.reconstruct_workflow(specimen, **kwargs)
    assert dict(control.source_declarations)["selected_channel"] == 1
    target[field] = np.timedelta64(1, "ns")
    with pytest.raises(sr.WorkflowError) as caught:
        sr.reconstruct_workflow(specimen, **kwargs)
    assert caught.value.code == (
        "workflow_input" if field == "channel_index" else "workflow_config"
    )


def test_precise_taper_dc_failure_retains_reconstruction_direction() -> None:
    case = constant_case(mode="2d")
    case.filtering.update(output_taper="cosine", precise_taper=False)
    assert np.isfinite(run(case).image).all()
    case.filtering["precise_taper"] = True
    with pytest.raises(sr.WorkflowError) as caught:
        run(case)
    error = caught.value
    assert error.code == "workflow_operation" and error.stage == "reconstruction"
    assert isinstance(error.__cause__, sr.ReconstructionError)
    assert type(error.time_index) is int and error.time_index == 0
    assert type(error.direction_index) is int and error.direction_index == 0


@pytest.mark.parametrize(
    "field,default,value",
    [
        ("explode_factor", Fraction(1), Fraction(1) + Fraction(1, 2**60)),
        ("wiener_increment", Fraction(0), Fraction(1, 2**1100)),
    ],
)
def test_single_options_must_equal_defaults_before_rounding(
    field: str, default: Fraction, value: Fraction
) -> None:
    assert value != default and float(value) == float(default)
    assert single(**{field: default}).image.dtype == np.float32
    option = "(?i)explode" if field == "explode_factor" else "(?i)increment"
    with pytest.raises(sr.ReconstructionError, match=option) as caught:
        single(**{field: value})
    assert caught.value.code == "reconstruction-domain"


def assert_single_validation(error: sr.ReconstructionError, argument: str, stage: str) -> None:
    """SP113 §5 permits the field or its validation stage to identify the failure."""
    assert error.code == "reconstruction-domain"
    message = str(error).lower()
    assert re.search(argument, message) or (
        "single-mixed-v1" in message and re.search(stage, message)
    ), message


@pytest.mark.parametrize("parameter", ["carriers_cyc_um", "modulation"])
@pytest.mark.parametrize("field", ["shape", "dtype"])
def test_single_parameters_validate_actual_ndarray_storage(parameter: str, field: str) -> None:
    class AdvertisedParameter(np.ndarray[Any, np.dtype[Any]]):
        """Expose nominally valid parameter metadata over genuine array storage."""

    if parameter == "carriers_cyc_um":
        valid = np.array([[0.125, 0.0]])
        invalid = np.zeros((1, 3)) if field == "shape" else np.array([[1j, 0j]])
        argument = "carrier"
    else:
        valid = np.array([[0.25 + 0.125j]])
        invalid = np.zeros((1, 2), dtype=complex) if field == "shape" else np.array([[True]])
        argument = "modulation"
    setattr(AdvertisedParameter, field, property(lambda self: getattr(valid, field)))
    control = single(**{parameter: valid.view(AdvertisedParameter)})
    np.testing.assert_array_equal(getattr(control, parameter), valid)
    supplied = invalid.view(AdvertisedParameter)
    assert getattr(supplied, field) != getattr(np.asarray(supplied), field)
    bands = declare()
    with pytest.raises(sr.ReconstructionError) as caught:
        sr.reconstruct_known(
            bands, single_transfer(), **known_options(bands, **{parameter: supplied})
        )
    assert_single_validation(caught.value, argument, r"parameter|(?:phase|stage)[\W_]*5\b")


@pytest.mark.parametrize("field", ["immersion_index", "numerical_aperture"])
def test_single_optics_bounds_apply_before_rounding(field: str) -> None:
    limit = Fraction(2) if field == "immersion_index" else Fraction(3, 2)
    kwargs = {"immersion_index": limit, "numerical_aperture": Fraction(3, 2)}
    assert single(**kwargs).image.dtype == np.float32
    kwargs[field] += Fraction(1, 2**60)
    assert kwargs[field] > limit and float(kwargs[field]) == float(limit)
    with pytest.raises(sr.ReconstructionError) as caught:
        single(**kwargs)
    assert_single_validation(
        caught.value, r"immersion|aperture|\bna\b", r"scalar|optic|(?:phase|stage)[\W_]*4\b"
    )


def test_public_reconstruct_known_annotations_resolve_at_runtime() -> None:
    assert "return" in get_type_hints(sr.reconstruct_known)


def test_subnormal_mrc_cell_requires_accurate_lateral_sampling(tmp_path: Path) -> None:
    cfg = config((), ())
    source = tmp_path / "source.mrc"
    fixture(source, cfg, x=1)
    header = sr.inspect(source)
    # The smallest positive binary32 cell in angstroms is 2**-149. It
    # represents one pitch exactly enough, but misses the other by over 40%.
    representable = 2**-149 / 10000
    cfg["overrides"] = {"sampling_um": {"x": representable}}
    correct = tmp_path / "correct.mrc"
    sr.write(correct, sr.harmonize(header, config=cfg))
    assert struct.unpack_from("<f", correct.read_bytes(), 40)[0] == 2**-149
    cfg["overrides"] = {"sampling_um": {"x": 1e-49}}
    info = sr.harmonize(header, config=cfg)
    with pytest.raises(sr.SimreconError) as caught:
        sr.write(tmp_path / "inaccurate.mrc", info)
    assert caught.value.code == "header_unrepresentable"


def test_decimal_channel_zero_exceeding_default_integer_digit_limit(tmp_path: Path) -> None:
    # M45's independent logical-channel, original spelling and persisted-byte checks.
    key_context(tmp_path, "0" * 4301, cli_boundary=False)


@pytest.mark.parametrize("operation", ["inspect", "read"])
def test_priism_file_reads_do_not_fetch_unselected_bytes(
    operation: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Observe actual descriptor advances, including Python buffer read-ahead.

    Keep the real streams and caller-selected buffering. Other I/O backends
    still face the byte-content checks but may bypass this observation.
    """
    source = tmp_path / "source.mrc"
    cfg = config(opaque=True)
    extension = b"opaque extension"
    header = fixture(source, cfg, extension=extension)
    allowed = [(0, 1024)]
    info = None
    if operation == "read":
        info = sr.harmonize(sr.inspect(source), config=cfg)
        # Plane 4 is orientation 1, phase 1. Each uint16 plane has 3x5 pixels.
        start = 1024 + len(extension) + 4 * 30
        allowed.append((start, start + 30))
    fetched: list[tuple[int, int]] = []
    real_open = io.open

    def observed(method: Any) -> Any:
        def read(*args: Any, **kwargs: Any) -> Any:
            fd = method.__self__.fileno()
            begin = os.lseek(fd, 0, os.SEEK_CUR)
            result = method(*args, **kwargs)
            end = os.lseek(fd, 0, os.SEEK_CUR)
            if end > begin:
                fetched.append((begin, end))
            return result

        return read

    def opened(file: Any, *args: Any, **kwargs: Any) -> Any:
        handle = real_open(file, *args, **kwargs)
        if isinstance(file, (str, Path)) and Path(file) == source:
            for name in ("read", "readinto", "read1", "readinto1"):
                if hasattr(handle, name):
                    monkeypatch.setattr(handle, name, observed(getattr(handle, name)))
        return handle

    monkeypatch.setattr(io, "open", opened)
    monkeypatch.setattr(builtins, "open", opened)
    if operation == "inspect":
        assert sr.inspect(source).original_header == header
    else:
        assert info is not None
        block = sr.read(info, plane_start=4, plane_stop=5)
        expected = plane({"orientation": 1, "phase": 1}, 3, 5, 6)
        np.testing.assert_array_equal(block.data, expected[None, ...])
    for begin, end in fetched:
        assert any(low <= begin < end <= high for low, high in allowed), (fetched, allowed)


@pytest.mark.parametrize("consumer", ["estimate", "reconstruct"])
@pytest.mark.parametrize("field", ["immersion_index", "numerical_aperture"])
def test_prepared_bands_optics_bounds_apply_before_rounding(consumer: str, field: str) -> None:
    """CE04 K24 and CE05 govern the supplied real values at both direct entries."""
    bands = controlled_bands(orders=2)
    table = unit_transfer()
    carriers = np.zeros((1, 2))
    limit = Fraction(2) if field == "immersion_index" else Fraction(3, 2)
    optics = dict(OPTICS, immersion_index=limit, numerical_aperture=Fraction(3, 2))

    def consume() -> Any:
        if consumer == "estimate":
            return sr.estimate_parameters(
                bands, table, initial_carriers_cyc_um=carriers, search_carriers=False, **optics
            )
        return sr.reconstruct_known(
            bands,
            table,
            carriers_cyc_um=carriers,
            modulation=np.ones((1, 1)),
            wiener=1.0,
            suppress_singularities=False,
            output_taper="none",
            **optics,
        )

    control = consume()
    assert dict(control.resolved_settings)[field] == limit
    assert np.isfinite(control.modulation if consumer == "estimate" else control.image).all()
    excess = limit + Fraction(1, 2**60)
    assert excess > limit and float(excess) == float(limit)
    optics[field] = excess
    error = sr.ParameterEstimationError if consumer == "estimate" else sr.ReconstructionError
    with pytest.raises(error, match=r"(?i)immersion|aperture|\bNA\b|optic|index"):
        consume()


@pytest.mark.parametrize("field", ["immersion_index", "numerical_aperture"])
def test_inactive_acquisition_optics_enforce_supplied_bounds(field: str) -> None:
    """CE06 §2 validates even unused optics before any binary64 rounding."""
    from c_acquisition_fixture import optics

    raw = raw_pattern()
    limit = Fraction(2) if field == "immersion_index" else Fraction(3, 2)
    kwargs = options(**optics(immersion_index=limit, numerical_aperture=Fraction(3, 2)))
    control = sr.prepare_acquisition_bands(raw, **kwargs)
    assert np.isfinite(control.quadratures).all()
    assert dict(control.resolved_settings)[field] == limit
    excess = limit + Fraction(1, 2**60)
    assert excess > limit and float(excess) == float(limit)
    kwargs[field] = excess
    with pytest.raises(sr.AcquisitionModeError, match=".+"):
        sr.prepare_acquisition_bands(raw, **kwargs)


@pytest.mark.parametrize("acquisition", [False, True], ids=["CE02", "CE06"])
@pytest.mark.parametrize("equalize", [False, True])
def test_subnormal_slope_preserves_normal_camera_sums(acquisition: bool, equalize: bool) -> None:
    raw = np.full((1, 1, 3, 2, 2, 2), 2.0**100, dtype=np.float32)
    slope = np.full((2, 2), 2.0**-1074, dtype=np.float64)
    kwargs = preparation_options(norders=2, flatfield_slope=slope, equalize=equalize)
    if acquisition:
        bands = sr.prepare_acquisition_bands(raw, acquisition_mode="3d", **kwargs)
    else:
        bands = sr.prepare_bands(raw, **kwargs)
    # alpha=1/8. The slope times counts is exactly 2**-974, so the corrected
    # pixels are 2**-977 and each four-pixel sum is the normal binary64 2**-975.
    # All six identical planes have unit gain, including when equalization runs.
    np.testing.assert_array_equal(bands.frame_sums, np.full((1, 1, 3, 2), 2.0**-975))
    np.testing.assert_array_equal(bands.equalization_gains, np.ones((1, 1, 3, 2)))


@pytest.mark.parametrize("field", ["numerical_aperture", "bead_diameter_um", "background_counts"])
def test_square_bead_bounds_apply_to_original_real_scalars(field: str) -> None:
    """CE03 still requires physical declarations with cleanup and compensation off."""
    raw = bead()
    limit = Fraction(3, 2)
    kwargs = settings(
        numerical_aperture=limit,
        immersion_index=limit,
        bead_diameter_um=Fraction(0),
        background_counts=Fraction(0),
        compensate_bead=False,
    )
    control = sr.prepare_bead_otf(raw, **kwargs)
    assert np.isfinite(control.transfer.samples).all()
    if field == "numerical_aperture":
        invalid = limit + Fraction(1, 2**60)
        assert invalid > limit
    else:
        invalid = -Fraction(1, 2**1100)
        assert invalid < 0
    assert float(invalid) == float(kwargs[field])
    kwargs[field] = invalid
    with pytest.raises(sr.OtfError, match=r"\S"):
        sr.prepare_bead_otf(raw, **kwargs)
