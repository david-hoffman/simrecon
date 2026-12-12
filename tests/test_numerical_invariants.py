"""Public numerical decisions with algebraic controls independent of FFT roundoff."""

from __future__ import annotations

import re
from math import pi, sin, sqrt
from typing import Any

import numpy as np
import pytest
from numpy.testing import assert_allclose

import simrecon as sr
from c_acquisition_fixture import events, optics, options
from c_estimation_fixture import dc_bands, estimate, rejection, unit_transfer
from c_known_fixture import blank, known, table
from c_workflow_oracle import constant_case
from c_workflow_support import run


def _prepare(raw: np.ndarray, acquisition: bool, **changes: Any) -> Any:
    settings: dict[str, Any] = dict(
        background=10, dxy_um=1, dz_um=0.5, norders=2, lateral_zoom=1, axial_zoom=1
    )
    settings.update(changes)
    if acquisition:
        return sr.prepare_acquisition_bands(raw, acquisition_mode="3d", **settings)
    return sr.prepare_bands(raw, **settings)


def _cancelling_frame() -> np.ndarray:
    raw = np.full((1, 1, 3, 2, 16, 16), 100, dtype=np.int16)
    raw[0, 0, 1, 0] = 10
    raw[0, 0, 1, 0, 0, :3] = [11, 14, 5]
    return raw


@pytest.mark.parametrize("acquisition", [False, True])
def test_additive_edges_preserve_singular_equalization_sum(acquisition: bool) -> None:
    # The default overlapping edge strips add and subtract each update.
    # (1+4-5)/512 stays zero, so the requested division is undefined.
    error = sr.AcquisitionModeError if acquisition else sr.SimreconError
    with pytest.raises(error, match="(?i)sum|equaliz|zero|divis"):
        _prepare(_cancelling_frame(), acquisition)


@pytest.mark.parametrize("acquisition", [False, True])
def test_disabled_equalization_and_signed_sine_and_edge_sums(acquisition: bool) -> None:
    raw = _cancelling_frame()
    frame = (0, 0, 1, 0)
    disabled = _prepare(raw, acquisition, equalize=False)
    assert disabled.equalization_gains[frame] == 1
    # Even a factor 11 in 1-norm per edge pass leaves norm <3. Allow 1024
    # binary64 roundoffs at that scale for updates and the 256-term sum.
    assert abs(disabled.frame_sums[frame]) < 4e-13

    # Sine weights instead give a negative sum. Each 1D weight sum is csc(a).
    a = pi / 32
    total = sin(a) * (sin(a) + 4 * sin(3 * a) - 5 * sin(5 * a)) / 512
    reference = 90 / (512 * sin(a) ** 2)
    sine = _prepare(raw, acquisition, edge_pixels=-1)
    assert_allclose(sine.frame_sums[frame], total, rtol=1e-12, atol=0)
    assert_allclose(sine.equalization_gains[frame], reference / total, rtol=1e-12, atol=0)

    raw[frame][0, 2] -= 1
    signed = _prepare(raw, acquisition)
    assert_allclose(signed.frame_sums[frame], -1 / 512, rtol=0, atol=4e-13)
    assert_allclose(signed.equalization_gains[frame], -90 * 256, rtol=3e-10, atol=0)


@pytest.mark.parametrize("acquisition", [False, True])
@pytest.mark.parametrize("phases", [3, 5])
def test_identical_phases_cancel_except_raw_nyquist(acquisition: bool, phases: int) -> None:
    raw = np.full((2, 1, phases, 2, 10, 10), 100, dtype=np.int16)
    raw[1, ..., ::2] += 1
    raw[1, ..., 1::2] -= 1
    result = _prepare(raw, acquisition, background=0, norders=(phases + 1) // 2, edge_pixels=0)
    # Nonzero harmonics sum roots of unity to zero. The alternating component
    # in time 1 survives in EVERY raw endpoint slot with unit coefficient.
    expected = np.zeros((2, 1, phases, 2, 10, 6), dtype=complex)
    expected[:, 0, 0, 0, 0, 0] = 100 * phases
    expected[1, 0, :, 0, 0, -1] = 1
    # 100 counts per phase after scaling, at most 5 phases. Allow 2048
    # roundoffs per count for short transforms, phase weights and reductions.
    assert_allclose(result.quadratures, expected, rtol=0, atol=1.2e-10)


@pytest.mark.parametrize("phases", [3, 5])
@pytest.mark.parametrize("floor", [False, True])
def test_zero_higher_energy_rejects_before_workflow_amplitude_floor(
    phases: int, floor: bool
) -> None:
    case = constant_case()
    case.raw = np.full((1, 1, phases, 2, 2, 4), 100, dtype=np.int16)
    case.acquisition["equalize"] = True
    if floor:
        case.carrier["amplitude_floors"] = np.array([0.25])
    # Uniform in space too, so the retained raw endpoint contributes no energy.
    # CE05 requires SY>0 at the known fit, before any amplitude adjustment.
    with pytest.raises(sr.WorkflowError) as caught:
        run(case)
    error = caught.value
    assert (error.code, error.stage) == ("workflow_operation", "estimation")
    assert isinstance(error.__cause__, sr.ParameterEstimationError)
    assert re.search(r"(?i)higher|\bSY\b|energy|regression|overlap", str(error.__cause__))


def test_identical_phases_with_nyquist_energy_support_known_workflow_fit() -> None:
    case = constant_case()
    case.raw[...] = [101, 99, 101, 99]
    case.acquisition["equalize"] = True
    case.carrier.update(phase_start_angle_rad=pi, amplitude_floors=np.array([0.25]))
    parameters = run(case).parameters
    (fit,) = events(parameters, "evaluation")
    # kx=-1/8 keeps +1/2 in the higher mask (3/8) but excludes it from
    # the lower (5/8). The 16 spatial samples have lower 300/sqrt(2)
    # and higher (-1)**x * (1+i)/sqrt(2) before the unit ramp.
    # For these short sums allow 2048 binary64 roundoffs on scale 300
    # (~7e-11 per overlap), hence <1e-9 relative error in either energy.
    assert_allclose([fit["SX"], fit["SY"]], [720000, 16], rtol=1e-9, atol=0)
    # The signed ramp sums to i-exp(i*pi/4)+1-exp(-i*pi/4) over x.
    # Dividing the overlap error by 300/sqrt(2) permits 1e-12 absolute
    # fit error. Unit normalization amplifies by at most 2/|a|, |a|>1e-3.
    a = complex(-sqrt(2), 2 - sqrt(2)) / 1200
    assert_allclose(parameters.raw_modulation, a, rtol=0, atol=1e-12)
    assert_allclose(parameters.modulation, 0.25 * a / abs(a), rtol=0, atol=5e-10)


def _combine(raw: np.ndarray) -> Any:
    settings = options(
        dxy_um=0.1, edge_pixels=10, equalize=True, combine_off_orders=np.array([1, 0])
    )
    return sr.prepare_acquisition_bands(
        raw, off_exposures=raw[..., None, :, :].copy(), **settings, **optics(numerical_aperture=1)
    )


def test_constant_on_off_has_zero_outside_noise() -> None:
    # C=trunc(2/.520)=3. DC is inside, ix=5 is outside. Every outside
    # coefficient vanishes for the constant plane, including native Nyquist.
    raw = np.ones((1, 1, 3, 1, 10, 10), dtype=np.int16)
    with pytest.raises(sr.AcquisitionModeError, match="(?i)noise|statistic|zero"):
        _combine(raw)


def test_small_resolved_on_off_noise_is_positive() -> None:
    raw = np.ones((1, 1, 3, 1, 10, 10), dtype=np.float32)
    step = 2.0**-23
    raw[..., 5, 5] += step
    # One float32 step adds a flat-modulus spectrum. The stored endpoint has
    # just one phase contribution, all other order-zero cells have three.
    cells = [i for j in range(-4, 6) for i in range(6) if i * i + j * j > 9]
    power = (step / 100) ** 2 * sum(1 if i == 5 else 9 for i in cells) / len(cells)
    (combination,) = events(_combine(raw), "off-combination")
    # Absolute coefficient errors of 2048 roundoffs per unit input sum
    # are <2e-4 of the impulse, so 1e-3 covers power and averaging.
    assert_allclose([combination["on_noise"], combination["off_noise"]], power, rtol=1e-3, atol=0)


def test_unit_phase_ramp_preserves_singular_equal_energy() -> None:
    # Two equal DC overlaps give SX=SY=4*(1/sqrt(2))**2. Rotation cannot
    # change either energy, even when its rounded components are inexact.
    carrier = np.array([[7 / 128, 0]])
    rejection(
        dc_bands(gain=1),
        unit_transfer(),
        carrier,
        "(?i)equal|singular|energy|combined",
        search_carriers=False,
    )


def test_unit_phase_ramp_retains_small_nonzero_energy_gap() -> None:
    carrier = np.array([[7 / 128, 0]])
    gain = 1 - 2.0**-40
    result = estimate(dc_bands(gain=gain), unit_transfer(), carrier, search_carriers=False)
    # Centered x labels -1 and 0 have equal weights. Forward uses SX alone,
    # hence no amplification by the small gap in the combined estimate.
    expected = gain * (1 + np.exp(-2j * pi * 7 / 128)) / 2
    assert_allclose(result.raw_modulation, expected, rtol=0, atol=4e-14)


def _within(shifts: list[int], width: int, **changes: Any) -> Any:
    raw = np.zeros((1, 1, len(shifts), 1, 4, width), dtype=np.int16)
    raw[0, 0, np.arange(len(shifts)), 0, 0, shifts] = 1
    settings = options(storage_order="z-major", drift_within=True, **changes)
    return sr.prepare_acquisition_bands(
        raw, off_exposures=raw[..., None, :, :].copy(), **settings, **optics()
    )


def test_widely_spaced_clock_cubic_interpolates_or_reports_failure() -> None:
    shifts = [0, 1, -1, 2]
    end = 2**28
    try:
        result = _within(
            shifts,
            8,
            fit_drift=True,
            adjust_phases=True,
            linespacing_um=100,
            header_timestamps=np.repeat([0, 1, 2, end], 2),
            header_phases_rad=np.repeat(np.arange(4) * pi / 2, 2),
        )
    except sr.AcquisitionModeError as error:
        # CE06 §6.2 allows an unresolved solve. The diagnostic alone cannot
        # establish its numerical cause, which needs independent review.
        assert re.search("(?i)cubic|drift|fit|rank|precision|solve|factor", str(error))
        return
    # All frequencies pass, so each correlation is a translated impulse.
    # A square cubic must hit all four samples. Newton interpolation gives
    # t - 3t(t-1)/2 + c*t(t-1)(t-2). Compute c from exact integer products.
    c = (4 - 2 * end + 3 * end * (end - 1)) / (2 * end * (end - 1) * (end - 2))
    expected = np.column_stack((shifts, np.zeros(4)))
    (fit,) = events(result, "cubic-fit")
    # At the nodes the interpolation map is the identity. Allow 1e-10 pixel
    # (far above short-transform error). A power-basis evaluation at end
    # loses ~2**56 in cancellation and cannot by itself justify success.
    assert_allclose(fit["evaluated_xy"], expected, rtol=0, atol=1e-10)
    assert_allclose(result.exposure_displacements_pixels[0, 0, 0], expected, rtol=0, atol=1e-10)
    # Scaling c3 by end keeps all coefficients O(1) in the Newton formula.
    assert_allclose(
        fit["coefficients"] * np.array([[1], [1], [end]]),
        [[2.5 + 2 * c, 0], [-1.5 - 3 * c, 0], [end * c, 0]],
        rtol=0,
        atol=1e-9,
    )


def test_high_pass_resolves_weak_translated_correlations() -> None:
    highpass = 2e8
    result = _within([0, 1, 2], 4, drift_filter_fraction=highpass)
    # Rd=25/26 exceeds the diagonal. For u=(r/(h*Rd))² < 1.4e-17,
    # (1-exp(-u))² = u² with relative error <=u. At ix=1,iy=0 the
    # square root of the cross modulus is 2/16 for these paired impulses.
    scale = (2 / 16) * (0.25 / (highpass * (25 / 26))) ** 4
    trace = events(result, "drift-correlation")
    values = np.array([e["cross_spectrum"][0, 0, 1] for e in trace])
    assert_allclose(values / scale, [1, -1j, -1], rtol=0, atol=1e-12)
    # In units of scale, sum (ix²+iy²)² over the full grid is 216.
    # The largest off-peak magnitude is 112, also the symmetric neighbor.
    # A 1e-12 relative sum error thus moves the parabola by <1e-11 pixel.
    assert_allclose(
        result.exposure_displacements_pixels[0, 0, 0], [[0, 0], [1, 0], [2, 0]], rtol=0, atol=1e-11
    )


def _bead(raw: np.ndarray) -> Any:
    return sr.prepare_bead_otf(
        raw,
        dxy_um=1,
        dz_um=1,
        linespacing_um=1,
        wavelength_nm=500,
        background_counts=0,
        compensate_bead=False,
    )


@pytest.mark.parametrize("center", [7, 8])
def test_bead_recentering_preserves_zero_cosine_sign_branch(center: int) -> None:
    raw = np.zeros((3, 2, 16, 16), dtype=np.float32)
    raw[:, 0, 8, center - 4 : center + 5 : 4] = [[21, 24, 21], [0, 19, 0], [0, 17, 0]]
    result = _bead(raw)
    # Q0 has mass 34 and peaks at center. After recentering C=2+14*cos(pi*kx/2)
    # and S=sqrt(3)/3. Radius 2 contains 2,2,3 cells at kx=0,1,2:
    # 2*16 + 2*2 - 3*12 = 0 exactly, so CE03 step 12 keeps positive phi.
    # A 1e-12 absolute budget allows >8000 roundoffs on unit-normalized
    # amplitudes for small transforms, centering and radial projection.
    assert_allclose(result.quadratures[1:3, 2, 0], [0, sqrt(3) / 102], rtol=0, atol=1e-12)
    assert 0 < result.quadrature_angles_rad[0] < pi / 2
    assert result.transfer.samples[1, 2, 0].real < 0


def test_bead_axial_projection_annihilates_centered_odd_cosine() -> None:
    raw = np.zeros((3, 2, 16, 16), dtype=np.float32)
    raw[:, 0, 8, 7:10] = [[0, 10, 4], [3, 11, 1], [3, 9, 1]]
    # Q0=[2,10,2] centers exactly at x=8. C=[-1,0,1] transforms to a
    # purely imaginary spectrum. Both Z=2 bins are self-conjugate, hence
    # every projected C is zero while S has a positive central impulse.
    with pytest.raises(sr.OtfError, match="(?i)angle|quadrature|cosine|singular|zero"):
        _bead(raw)


def test_direct_wiener_zero_at_third_time_rejects() -> None:
    bands = blank(shape=(3, 1, 3, 6, 4, 4))
    transfer = table(constant=True)
    valid = known(bands, transfer, wiener=1, wiener_increment=-1 + 2.0**-40)
    # Eight unit-scale roundoffs cover dividing by three and preincrements.
    endpoint = dict(valid.resolved_settings)["effective_wiener"][-1]
    assert_allclose(endpoint, 2.0**-40, rtol=0, atol=1e-15)
    # CE06 §9 requires the last value w+increment to be strictly positive,
    # independently of roundoff from three successive additions of -1/3.
    with pytest.raises(sr.ReconstructionError, match="(?i)wiener|positive|increment"):
        known(bands, transfer, wiener=1, wiener_increment=-1)


def test_workflow_wiener_zero_at_third_time_is_configuration_error() -> None:
    case = constant_case(times=3)
    case.filtering.update(wiener=0.7, wiener_increment=-0.7 + 2.0**-40)
    assert_allclose(run(case).effective_wiener[-1], 2.0**-40, rtol=0, atol=1e-15)
    case.filtering["wiener_increment"] = -0.7
    with pytest.raises(sr.WorkflowError) as caught:
        run(case)
    assert caught.value.code == "workflow_config"


@pytest.mark.parametrize(
    "end,duplicate,last_shift",
    [
        (2**28, True, 2),
        (2**28, True, -1),
        (2**28, False, 2),
        (3, True, -1),
        (4, False, 2),
    ],
)
def test_five_point_cubic_projects_onto_all_three_powers(
    end: int, duplicate: bool, last_shift: int
) -> None:
    times = [0, 1, 2, end if duplicate else 3, end]
    shifts = [0, 1, -1, 2, last_shift]
    # CE06 §6.2. Three distinct nonzero times guarantee full column rank.
    # The four responses after the anchor have a single residual direction.
    # With a duplicate it subtracts half the difference from each endpoint
    # with opposite signs. Otherwise each weight is proportional to
    # 1/(t_i * product(t_i-t_j, j!=i)), the cubic Lagrange leading weight
    # divided by t_i. It annihilates t, t² and t³. Keep integer arithmetic
    # through projection, rounding each predicted displacement only once.
    if duplicate:
        w = [0, 0, -1, 1]
    else:
        w = [
            -3 * end * (end - 2) * (end - 3),
            3 * end * (end - 1) * (end - 3),
            -end * (end - 1) * (end - 2),
            6,
        ]
    norm2 = sum(x * x for x in w)
    dot = sum(x * d for x, d in zip(w, shifts[1:], strict=True))
    projected = [0.0] + [(d * norm2 - x * dot) / norm2 for x, d in zip(w, shifts[1:], strict=True)]
    try:
        result = _within(
            shifts,
            8,
            fit_drift=True,
            adjust_phases=True,
            linespacing_um=100,
            header_timestamps=np.repeat(times, 2),
            header_phases_rad=np.repeat(np.arange(5) * 2 * pi / 5, 2),
        )
    except sr.AcquisitionModeError as error:
        # Only the wide clock may need an explicit unresolved-precision
        # failure here. Review must establish its numerical cause.
        if end != 2**28:
            raise
        assert re.search("(?i)cubic|drift|fit|rank|precision|solve|factor", str(error))
        return
    (fit,) = events(result, "cubic-fit")
    expected = np.column_stack((projected, np.zeros(5)))
    # Projection has Euclidean norm one. Four response errors of at most
    # 1e-10 pixel as for the square impulse control cost at most 2e-10
    # in Euclidean norm, and hence per predicted coordinate.
    assert_allclose(fit["evaluated_xy"], expected, rtol=0, atol=2e-10)
    assert_allclose(result.exposure_displacements_pixels[0, 0, 0], expected, rtol=0, atol=2e-10)
    # Recover Newton coefficients from the predictions at 1, 2 and end.
    # end*c is O(1), with error below 2e-9 even for end=3.
    a = projected[1]
    b = projected[2] / 2 - a
    c = (projected[-1] / end - a - b * (end - 1)) / ((end - 1) * (end - 2))
    assert_allclose(
        fit["coefficients"] * np.array([[1], [1], [end]]),
        [[a - b + 2 * c, 0], [b - 3 * c, 0], [end * c, 0]],
        rtol=0,
        atol=2e-9,
    )


def _quarter_period_bead(scale: int) -> np.ndarray:
    raw = np.zeros((3, 2, 20, 20), dtype=np.float32)
    raw[:, 0, 10, 5:16:5] = scale * np.array([[21, 24, 21], [0, 19, 0], [0, 17, 0]])
    return raw


def test_bead_positive_rescaling_preserves_zero_sign_and_normalized_transfer() -> None:
    # CE03 steps 5,7,11,12. Spacing 5 on 20 pixels gives the same quarter
    # period as spacing 4 on 16. The sign bin is still r=2, with kx counts
    # 2,2,3. C vanishes there, S>0. The common scale is 1/(34*input scale).
    original, scaled = (_bead(_quarter_period_bead(scale)) for scale in (1, 9))
    for result in (original, scaled):
        assert_allclose(result.quadratures[1:3, 2, 0], [0, sqrt(3) / 102], rtol=0, atol=1e-12)
        assert 0 < result.quadrature_angles_rad[0] < pi / 2
        assert result.transfer.samples[1, 2, 0].real < 0
    # Allow 1e-12 per normalized quadrature on each side as for N=16.
    # The cosine norm is at least 4*(38/5)/34 from bins 0 and 1 alone.
    # Thus 22 cells of error per norm perturb atan(b/a) by <4e-11
    # radians per result, leaving 1e-10 for the combined comparison.
    assert_allclose(original.quadratures, scaled.quadratures, rtol=0, atol=2e-12)
    assert_allclose(original.transfer.samples, scaled.transfer.samples, rtol=0, atol=1e-10)


@pytest.mark.parametrize("delta", [-(2.0**-30), 2.0**-30])
def test_bead_small_nonzero_sign_survives_axial_projection(delta: float) -> None:
    raw = _quarter_period_bead(1)
    raw[0, 0, 10, 9:12:2] = delta
    result = _bead(raw)
    # Equal impulses at +/-1 leave the center fixed. Each contributes
    # delta/3 to C and Q0. Their real radius-2 contribution exceeds
    # 1e-11 after normalization, well above the 1e-12 amplitude budget.
    cosine_mean = (2 + 2 * np.cos(pi / 10) + 3 * np.cos(pi / 5)) / 7
    expected = 2 * delta * cosine_mean / (102 + 2 * delta)
    assert_allclose(result.quadratures[1, 2, 0], expected, rtol=0, atol=1e-12)
    phi = result.quadrature_angles_rad[0]
    if delta < 0:
        assert pi < phi < 3 * pi / 2
    else:
        assert -pi / 2 < phi < 0


def test_complex_sideband_equal_energy_survives_unit_phase_ramp() -> None:
    bands = dc_bands(gain=1)
    bands.quadratures[0, 0, :, 0, 0, 0] = [13, 5, 12]
    # The overlaps differ in phase even before the ramp, but the energy
    # gap is still 4*(13² - (5² + 12²))/2 = 0. Both energies are 338.
    rejection(
        bands,
        unit_transfer(),
        np.array([[7 / 128, 0]]),
        "(?i)equal|singular|energy|combined",
        search_carriers=False,
    )


@pytest.mark.parametrize("acquisition", [False, True])
def test_common_fractional_slope_preserves_zero_equalization_sum(acquisition: bool) -> None:
    # Even the binary64 approximation to 0.1 is a single common factor
    # multiplying (1+4-5)/512. Rounding the three products independently
    # must not turn that exact zero into a usable divisor.
    slope = np.full((16, 16), 0.1)
    error = sr.AcquisitionModeError if acquisition else sr.SimreconError
    with pytest.raises(error, match="(?i)sum|equaliz|zero|divis"):
        _prepare(_cancelling_frame(), acquisition, flatfield_slope=slope)


@pytest.mark.parametrize("side", [2, 16])
@pytest.mark.parametrize("acquisition", [False, True])
def test_symmetric_sine_corners_preserve_exact_sum_cancellation(
    side: int, acquisition: bool
) -> None:
    raw = np.full((1, 1, 3, 2, side, side), 100, dtype=np.int16)
    frame = (0, 0, 1, 0)
    plane = raw[frame]
    plane.fill(10)
    plane[0, 0], plane[0, -1], plane[-1, 0] = 11, 14, 5
    # Every corner has weight s² by sin(pi-a)=sin(a). The reference has
    # total weight 1/s². A single count below background at the remaining
    # corner therefore supplies a valid signed divisor.
    s = sin(pi / (2 * side))
    plane[-1, -1] = 9
    valid = _prepare(raw, acquisition, edge_pixels=-1)
    # Allow for modest cancellation (absolute sum 11 times the result),
    # high-angle sine rounding and the at most 256-term reference sum.
    assert_allclose(valid.frame_sums[frame], -(s**2) / (2 * side**2), rtol=2e-12, atol=0)
    assert_allclose(valid.equalization_gains[frame], -90 / s**4, rtol=2e-12, atol=0)
    # Removing that count leaves (1+4-5)*s²/(2*side²), exactly zero.
    plane[-1, -1] = 10
    error = sr.AcquisitionModeError if acquisition else sr.SimreconError
    with pytest.raises(error, match="(?i)sum|equaliz|zero|divis"):
        _prepare(raw, acquisition, edge_pixels=-1)


def test_sine_cancellation_in_summed_off_exposures_only_rejects_selected_division() -> None:
    raw = np.full((1, 1, 3, 2, 2, 2), 100, dtype=np.int16)
    off = np.repeat(raw[..., None, :, :], 2, axis=4)
    frame = (0, 0, 1, 0)
    # Each off exposure alone has nonzero sum (+5 and -5 counts).
    # CE06 §3 applies the window to their corrected sum, giving zero.
    off[frame] = [[[11, 14], [10, 10]], [[10, 10], [5, 10]]]
    single = raw[..., None, :, :].copy()
    single[frame] = [[[11, 14], [5, 10]]]
    valid = _prepare(raw, True, edge_pixels=-1, off_exposures=single)
    assert abs(valid.off_frame_sums[frame]) < 1e-14
    assert valid.off_equalization_gains[frame] == 1
    with pytest.raises(sr.AcquisitionModeError, match="(?i)sum|equaliz|zero|divis"):
        _prepare(raw, True, edge_pixels=-1, off_exposures=off)


@pytest.mark.parametrize("periods", [5, 7])
def test_bead_lattice_exact_sign_bin_null_survives_scaling(periods: int) -> None:
    side = 4 * periods
    center = side // 2
    raw = np.zeros((3, 2, side, side), dtype=np.float32)
    raw[0, 0, 2::4, 2::4] = 3
    raw[:, 0, center, center] = [33, 31, 29]
    # Q0 is the unit lattice plus 30 at center. C is the unit lattice,
    # S a single sqrt(3)/3 impulse. A sum of fifth or seventh roots is
    # zero unless the frequency is a multiple of periods on BOTH axes.
    # The sign bin has no such cell, but r=periods has positive C.
    sign_bin = side // 8
    expected_sine = sqrt(3) / (3 * (periods**2 + 30))
    original, scaled = _bead(raw), _bead(5 * raw)
    for result in (original, scaled):
        # Twice the N=20 amplitude allowance for the longer transforms.
        assert_allclose(
            result.quadratures[1:3, sign_bin, 0], [0, expected_sine], rtol=0, atol=2e-12
        )
        assert 0 < result.quadrature_angles_rad[0] < pi / 2
        assert result.transfer.samples[1, sign_bin, 0].real < 0
    # At most 30 cells per norm and sine norm >0.2 bound the angle error
    # by sqrt(2)*30*2e-12/0.2 per result. All normalized |C|+|S| <1.
    assert_allclose(original.transfer.samples, scaled.transfer.samples, rtol=0, atol=1e-9)


def test_fractional_bead_quadratures_keep_sign_when_scale_clears_thirds() -> None:
    raw = np.zeros((3, 2, 20, 20), dtype=np.float32)
    raw[:, 0, 10, 5:16:5] = [[7, 8, 7], [0, 7, 0], [0, 5, 0]]
    # Unscaled Q0 has mass 34/3. C is (2+14*cos(pi*kx/2))/3, with the
    # same exact r=2 null as the integer control. S is sqrt(3)/3.
    original, scaled = _bead(raw), _bead(3 * raw)
    for result in (original, scaled):
        assert_allclose(result.quadratures[1:3, 2, 0], [0, sqrt(3) / 34], rtol=0, atol=1e-12)
        assert 0 < result.quadrature_angles_rad[0] < pi / 2
        assert result.transfer.samples[1, 2, 0].real < 0
    # The same normalized cosine norm as the integer N=20 control bounds
    # the angle error, even when the unscaled C contains thirds.
    assert_allclose(original.transfer.samples, scaled.transfer.samples, rtol=0, atol=1e-10)


def _constant_orders(layout: str) -> Any:
    from c_estimation_fixture import transfer_record

    samples = np.array([[[3], [3]], [[1], [1]]])
    if layout == "full":
        samples = samples.reshape(2, 1, 1, 2)
    return transfer_record(2, layout=layout, samples=samples, dkr=1, dkz=1)


@pytest.mark.parametrize("layout", ["radial", "full"])
def test_constant_stencil_preserves_value_and_still_requires_all_vertices(layout: str) -> None:
    transfer = _constant_orders(layout)
    # A constant stencil is a fixed point, independent of the split into
    # weights 1-u and u. At u=1 the second lateral vertex is out of range
    # even though its weight vanishes and the table is constant.
    with pytest.raises(sr.OtfError, match=".+"):
        sr.sample_otf(transfer, 1, 0, 0, dkz_cyc_um=1, order=0)
    # At scale 3, four binary64 roundoffs for 1-u, two products and
    # their sum contribute at most 3 * 4 * 2**-53 to first order.
    sample = sr.sample_otf(transfer, 0.01, 0, 0, dkz_cyc_um=1, order=0)
    assert_allclose(sample, 3, rtol=0, atol=2e-15)


@pytest.mark.parametrize("layout", ["radial", "full"])
def test_shifted_constant_transfer_keeps_equal_dc_overlaps_singular(layout: str) -> None:
    carrier = np.array([[0.01, 0]])
    transfer = _constant_orders(layout)
    bands = dc_bands(gain=1)
    # A real, resolvable perturbation of the side gives SY/SX=gain².
    # As in the unit-transfer control, the two x labels are -1 and 0,
    # and the forward estimate is well conditioned even at a small gap.
    gain = 1 + 2.0**-40
    bands.quadratures[0, 0, :, 0, 0, 0] = [3, gain, 0]
    valid = estimate(bands, transfer, carrier, search_carriers=False)
    expected = gain * (1 + np.exp(-2j * pi * 0.01)) / 2
    assert_allclose(valid.raw_modulation, expected, rtol=0, atol=4e-14)
    # The exact pair is 3*1/sqrt(10) and 1*3/sqrt(10) at each voxel,
    # before applying the energy-preserving rotation. SX=SY=36/10.
    bands.quadratures[0, 0, :, 0, 0, 0] = [3, 1, 0]
    rejection(bands, transfer, carrier, "(?i)equal|singular|energy|combined", search_carriers=False)


def test_periodic_on_off_noise_vanishes_when_last_harmonic_is_at_cutoff() -> None:
    raw = np.ones((1, 1, 3, 1, 10, 10), dtype=np.int16)
    raw[..., ::5] = 2
    settings = options(
        dxy_um=0.1,
        combine_off_orders=np.array([1, 0]),
        off_exposures=raw[..., None, :, :].copy(),
    )
    settings.update(optics(wavelength_nm=520, numerical_aperture=1, immersion_index=1.25))
    # The two identical five-column blocks cancel odd kx and identical
    # rows cancel nonzero ky. For C=3 the sole outside coefficient is at
    # (4,0), with modulus 3 phases * 20 extra counts * alpha=0.6.
    valid = sr.prepare_acquisition_bands(raw, **settings)
    (combination,) = events(valid, "off-combination")
    outside = sum(i * i + j * j > 9 for j in range(-4, 6) for i in range(6))
    # The harmonic is 1/6 the DC scale, permitting 1e-11 relative error
    # in its power for the short Fourier sums and mean.
    assert_allclose(
        [combination["on_noise"], combination["off_noise"]], 0.6**2 / outside, rtol=1e-11, atol=0
    )
    # CE06 §4 includes equality. C=4 puts every nonzero mode inside,
    # leaving a nonempty outside region with zero noise on both inputs.
    settings["wavelength_nm"] = 500
    with pytest.raises(sr.AcquisitionModeError, match="(?i)noise|statistic|zero"):
        sr.prepare_acquisition_bands(raw, **settings)


@pytest.mark.parametrize(
    "mode,delta",
    [
        ("sphere", 0),
        ("auto", 0),
        ("scalar", 0),
        ("camera", 0),
        ("exposure", 0),
        ("fractional-x", 0),
        ("fractional-z", 0),
        ("sphere", 2.0**-18),
        ("sphere", -(2.0**-18)),
        ("auto", 2.0**-18),
        ("scalar", -(2.0**-18)),
    ],
)
def test_bead_lattice_sign_after_background_centering_and_sphere(mode: str, delta: float) -> None:
    z = 3 if mode.startswith("fractional") else 2
    raw = np.zeros((3, z, 20, 20), dtype=np.float32)
    raw[0, 0, 2::4, 2::4] = 3
    raw[:, 0, 10, 10] = [33 + delta, 31, 29]
    settings: dict[str, Any] = dict(background_counts=0, compensate_bead=mode == "sphere")
    center = np.array([10.0, 10.0, 0.0])
    if mode == "auto":
        settings["background_counts"] = None
    elif mode == "scalar":
        settings["background_counts"] = 0.1
    elif mode == "camera":
        settings.update(background_map=np.full((20, 20), 0.1), slope_map=np.ones((20, 20)))
    elif mode == "exposure":
        settings["exposure_background_counts"] = np.full((z, 3), 0.1)
    elif mode.startswith("fractional"):
        # A common extra count changes Q0 only. Neighbors 0,1 about
        # height 31 give offset (1/2)/(62-1) in the selected dimension.
        axial = mode == "fractional-z"
        raw[:, 1 if axial else 0, 10, 10 if axial else 11] += 1
        center[2 if axial else 0] += 1 / 122

    result = sr.prepare_bead_otf(
        raw, dxy_um=1, dz_um=1, linespacing_um=1, wavelength_nm=500, **settings
    )
    assert_allclose(result.center_pixels_xyz, center, rtol=0, atol=1e-13)
    # Every background is spatially constant per plane, affecting only
    # lateral DC. The unit cosine lattice has a vanishing fifth-root sum
    # in at least one axis at EACH r=2 cell. The (5,0) harmonic survives.
    # Phase ramps preserve these zeros and have positive real part here.
    # For diameter .12, u <= .12*pi*sqrt(1.5²+.5²+.5²) < .63, so the
    # sphere factor is >= 1-u²/10 > .96 everywhere.
    c, s = result.quadratures[1:3, 2, 0].real
    assert result.quadratures[1, 5, 0].real > 0
    assert s > 0
    # The two center impulses delta/3 and sqrt(3)/3 share weights and
    # normalization. Q0 absolute mass <=136 gives s>0.004 here. Allow
    # 2e-12 per normalized amplitude as for the unweighted lattice.
    assert_allclose(c / s, delta / sqrt(3), rtol=0, atol=1e-9)
    phi = result.quadrature_angles_rad[0]
    if delta == 0:
        assert 0 < phi < pi / 2
        assert result.transfer.samples[1, 2, 0].real < 0
    elif delta > 0:
        assert -pi / 2 < phi < 0
    else:
        assert pi < phi < 3 * pi / 2


@pytest.mark.parametrize("sign", [1, -1])
def test_sphere_weights_break_unweighted_bead_ring_cancellation(sign: int) -> None:
    raw = np.zeros((3, 2, 20, 20), dtype=np.float32)
    # Q0 shoulders are 14, peak 20. C = sign * (2+14*cos(pi*kx/2)).
    # S is the same positive center impulse in both cases.
    raw[:, 0, 10, 5:16:5] = np.array(
        [
            [14 + 14 * sign, 20 + 4 * sign, 14 + 14 * sign],
            [14 - 7 * sign, 21 - 2 * sign, 14 - 7 * sign],
            [14 - 7 * sign, 19 - 2 * sign, 14 - 7 * sign],
        ]
    )
    result = sr.prepare_bead_otf(
        raw, dxy_um=1, dz_um=1, linespacing_um=1, wavelength_nm=500, background_counts=0
    )
    # For sign +1, 2*16 + 2*2 - 3*12 cancels before weighting. Every
    # negative cell (kx=2) has larger shifted radius than any positive
    # one. The sphere response averages sinc(u*r) with weights 3*r² on
    # [0,1], strictly decreasing for 0<u<pi. Division makes C negative.
    assert sign * result.quadratures[1, 2, 0].real < 0
    phi = result.quadrature_angles_rad[0]
    if sign > 0:
        assert pi < phi < 3 * pi / 2
    else:
        assert -pi / 2 < phi < 0


@pytest.mark.parametrize("height,width", [(12, 12), (3, 2)])
@pytest.mark.parametrize("acquisition", [False, True])
def test_unequal_sine_weights_can_have_exact_zero_sum(
    height: int, width: int, acquisition: bool
) -> None:
    raw = np.full((1, 1, 3, 2, height, width), 100, dtype=np.int16)
    frame = (0, 0, 1, 0)
    plane = raw[frame]
    plane.fill(10)
    if height == 12:
        # With a=pi/24, sin(a)+sin(pi/3-a)-sin(pi/3+a)=0.
        plane[[0, 3, 4], 0] = [11, 11, 9]
    else:
        # The three row weights give 1/2 - 1 + 1/2.
        plane[:, 0] = [11, 9, 11]
    # One float32 step above or below 10 in another corner leaves a
    # small resolved signed sum. Both 1D weight sums are cosecants.
    weight = sin(pi / (2 * height)) * sin(pi / (2 * width))
    for step in (2.0**-20, -(2.0**-20)):
        neighbor = raw.astype(np.float32)
        neighbor[frame][0, -1] += step
        result = _prepare(neighbor, acquisition, edge_pixels=-1)
        # Absolute terms sum to <1.6e7 times the residual. Allow 256
        # unit roundoffs on those terms plus the reference sum and ratio.
        expected = step * weight / (2 * height * width)
        assert_allclose(result.frame_sums[frame], expected, rtol=1e-6, atol=0)
        assert_allclose(
            result.equalization_gains[frame], 90 / (step * weight**2), rtol=1e-6, atol=0
        )

    error = sr.AcquisitionModeError if acquisition else sr.SimreconError
    with pytest.raises(error, match="(?i)sum|equaliz|zero|divis"):
        _prepare(raw, acquisition, edge_pixels=-1)


def test_orthogonal_periodic_on_off_patterns_have_no_diagonal_noise() -> None:
    raw = np.ones((1, 1, 3, 1, 10, 10), dtype=np.int16)
    raw[..., ::5] += 1
    raw[..., ::5, :] += 1
    settings = options(
        dxy_um=0.1,
        combine_off_orders=np.array([1, 0]),
        off_exposures=raw[..., None, :, :].copy(),
    )
    settings.update(optics(wavelength_nm=520, numerical_aperture=1, immersion_index=1.25))
    # This sum has neither identical rows nor identical columns. Linearity
    # puts all harmonics on the two axes. For C=3 the outside half-plane
    # contains (4,0),(0,4),(0,-4), each with the same 0.6 modulus and
    # short-transform error budget as the single-axis control.
    valid = sr.prepare_acquisition_bands(raw, **settings)
    (combination,) = events(valid, "off-combination")
    outside = sum(i * i + j * j > 9 for j in range(-4, 6) for i in range(6))
    assert_allclose(
        [combination["on_noise"], combination["off_noise"]],
        3 * 0.6**2 / outside,
        rtol=1e-11,
        atol=0,
    )
    settings["wavelength_nm"] = 500
    with pytest.raises(sr.AcquisitionModeError, match="(?i)noise|statistic|zero"):
        sr.prepare_acquisition_bands(raw, **settings)


@pytest.mark.parametrize("center_change", [0, -0.125, 0.125])
def test_bead_slope_at_dark_pixel_preserves_compensated_lattice_sign(center_change: float) -> None:
    raw = np.zeros((3, 2, 20, 20), dtype=np.float32)
    raw[0, 0, 2::4, 2::4] = 3
    raw[:, 0, 10, 10] = [33, 31, 29]
    slope = np.full((20, 20), 1.1)
    slope[10, 10] += center_change

    def prepare() -> Any:
        return sr.prepare_bead_otf(
            raw,
            dxy_um=1,
            dz_um=1,
            linespacing_um=1,
            wavelength_nm=500,
            background_map=np.zeros((20, 20)),
            slope_map=slope,
        )

    original = prepare()
    slope[1, 1] += 0.125  # Zero at every z and phase, so no corrected sample changes.
    changed = prepare()
    for result in (original, changed):
        # The uniform part of C vanishes at every r=2 cell by fifth roots.
        # The remaining center impulses C=change and S=(1.1+change)/sqrt(3)
        # share positive sphere weights and the common normalization.
        c, s = result.quadratures[1:3, 2, 0].real
        assert s > 0
        expected = sqrt(3) * center_change / (1.1 + center_change)
        assert_allclose(c / s, expected, rtol=0, atol=1e-9)
        phi = result.quadrature_angles_rad[0]
        if center_change == 0:
            assert 0 < phi < pi / 2
            assert result.transfer.samples[1, 2, 0].real < 0
        elif center_change < 0:
            assert pi < phi < 3 * pi / 2
        else:
            assert -pi / 2 < phi < 0
    # Q0 mass <65 and sphere response >.96 imply S>.008. At 2e-12
    # per normalized amplitude, the ratio error is <1e-9 and the 22-cell
    # norms perturb the angle by <4e-10 radians per result.
    assert_allclose(original.transfer.samples, changed.transfer.samples, rtol=0, atol=1e-9)


def test_off_noise_cutoff_is_invariant_to_slope_at_zero_corrected_count() -> None:
    raw = np.ones((1, 1, 3, 1, 10, 10), dtype=np.int16)
    raw[..., ::5] += 1
    raw[..., ::5, :] += 1
    outside = sum(i * i + j * j > 9 for j in range(-4, 6) for i in range(6))
    for dark_slope in (1, 1.125):
        slope = np.ones((10, 10))
        slope[1, 1] = dark_slope
        # Both inputs have raw=background at (1,1). After correction
        # the sum of two axial patterns still has no diagonal harmonics.
        settings = options(
            dxy_um=0.1,
            background=1,
            flatfield_slope=slope,
            combine_off_orders=np.array([1, 0]),
            off_exposures=raw[..., None, :, :].copy(),
        )
        settings.update(optics(wavelength_nm=520, numerical_aperture=1, immersion_index=1.25))
        valid = sr.prepare_acquisition_bands(raw, **settings)
        (combination,) = events(valid, "off-combination")
        # Removing DC leaves the same three outside powers and the same
        # error budget as the orthogonal period-five control at C=3.
        assert_allclose(
            [combination["on_noise"], combination["off_noise"]],
            3 * 0.6**2 / outside,
            rtol=1e-11,
            atol=0,
        )
        settings["wavelength_nm"] = 500
        with pytest.raises(sr.AcquisitionModeError, match="(?i)noise|statistic|zero"):
            sr.prepare_acquisition_bands(raw, **settings)
