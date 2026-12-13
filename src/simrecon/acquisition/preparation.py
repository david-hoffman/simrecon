"""Camera correction, ordered edges and native SVN307 phase quadratures.

Repository-relative scientific conventions:
docs/architecture/reconstruction-walkthrough.md#camera-correction-edges-and-equalization
docs/architecture/reconstruction-walkthrough.md#band-separation-phase-measurements-to-quadratures
Only root-facade exports are supported public APIs.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import chain
from numbers import Integral, Real
from typing import Any

import numpy as np
from numpy.typing import NDArray

from ..models import SimreconError
from ..optical_transfer import _reduce_root_cycles

FloatArray = NDArray[np.float64]
ComplexArray = NDArray[np.complex128]
_INT_MAX = 2**31 - 1
_REFERENCE = (
    ("helpers.c", "b6893620163141746d4c869b373a4e52cd53fdeca6293512541f2b9561a5c206"),
    ("sirecon.c", "3f15d3dfddf4db21c8f166de63820870c9775e22a954b6df1ba8be625622c567"),
    ("small_math_funcs.c", "a2d277683f03d38bf924b15e21496cad5595524bc1210c7b1f62c7b851826e3e"),
    ("sirecon.h", "f493fb31f18423cdc1ae8c7b630bd65777fcf938d0ef580bc963885ddd25a629"),
    ("Makefile", "1dbf51496c6159acf0c00054197c53f57ba93ddc1a1440145a4ed6dc8d13d9a4"),
    (
        "usr_local/include/fftw3.h",
        "8065447638c2cc8451c415248a89c74de4c5f2d1abbac9966454d7aef1b6839d",
    ),
)


@dataclass
class PreparedBands:
    """Prepared quadratures, scalar noise factors and explicit preparation metadata.

    Arrays own writable storage independent of the caller and of one another.
    Quadratures use detector-count units and unnormalized forward Fourier sums.
    The slot order is zero, even first, odd first, even second, odd second, etc.
    """

    quadratures: ComplexArray
    noise_variance_factors: FloatArray
    separation_matrices: FloatArray
    phase_angles_rad: FloatArray
    frame_sums: FloatArray
    equalization_gains: FloatArray
    background_after: FloatArray
    slope_after: FloatArray
    sentinel_frames: tuple[tuple[int, int, int, int], ...]
    input_shape: tuple[int, ...]
    input_scale: float
    dxy_um: float
    dz_um: float
    lateral_zoom: int
    axial_zoom: int
    edge_pixels: int
    equalize: bool
    equalize_z: bool
    equalize_time: bool
    phase_policy: str
    source_revision: str = "SVN307"
    reference_sha256: tuple[tuple[str, str], ...] = _REFERENCE


def _invalid(name: str, message: str) -> SimreconError:
    """Construct an argument-domain error without exposing a partial result."""
    return SimreconError("preparation-domain", f"{name}: {message}")


def _is_integer_scalar(value: Any) -> bool:
    """Distinguish integer declarations from durations and flags."""
    kind = type(value)
    return issubclass(kind, Integral) and not issubclass(kind, (bool, np.bool_, np.timedelta64))


def _is_real_scalar(value: Any) -> bool:
    """Accept real numbers through binary64, including platform aliases."""
    kind = type(value)
    if not issubclass(kind, Real) or issubclass(kind, (bool, np.bool_, np.timedelta64)):
        return False
    if issubclass(kind, np.floating):
        precision = np.finfo(kind)
        binary64 = np.finfo(np.float64)
        return (
            precision.nmant <= binary64.nmant
            and precision.maxexp <= binary64.maxexp
            and precision.minexp >= binary64.minexp
        )
    return True


def _integer(value: Any, name: str, *, positive: bool = True) -> int:
    """Resolve a source signed 32-bit integer scalar."""
    if not _is_integer_scalar(value):
        raise _invalid(name, "must be an integer scalar")
    result = int(value)
    if not -(2**31) <= result <= _INT_MAX or (positive and result <= 0):
        raise _invalid(name, "outside the positive count/zoom or signed 32-bit index range")
    return result


def _real(value: Any, name: str, *, positive: bool = False) -> float:
    """Resolve a finite real scalar without accepting booleans or arrays."""
    if not _is_real_scalar(value):
        raise _invalid(name, "must be a finite real scalar")
    try:
        result = float(value)
    except (OverflowError, ValueError) as error:
        raise _invalid(name, "not representable as a finite real scalar") from error
    if not math.isfinite(result) or (positive and result <= 0):
        raise _invalid(name, "must be finite" + (" and positive" if positive else ""))
    return result


def _array_metadata(value: Any, name: str, shape: tuple[int, ...]) -> NDArray[Any]:
    """Check shape and standard real dtype before any array-sized operation."""
    if not issubclass(type(value), np.ndarray):
        raise _invalid(name, "must be a NumPy array")
    value = np.asarray(value)
    if value.shape != shape:
        raise _invalid(name, f"shape must be {shape}")
    dtype = value.dtype
    if not (
        (dtype.kind in "iu" and dtype.itemsize in (1, 2, 4, 8))
        or (dtype.kind == "f" and dtype.itemsize in (2, 4, 8))
    ):
        raise _invalid(name, "dtype must be a standard real integer or float16/32/64")
    return value


def _finite(value: NDArray[Any], name: str) -> None:
    """Reject nonfinite input values or numerical operation results."""
    if not np.isfinite(value).all():
        raise _invalid(name, "nonfinite values or numerical overflow")


def _array(value: Any, name: str, shape: tuple[int, ...]) -> FloatArray:
    """Copy a validated real array to owned binary64 storage."""
    value = _array_metadata(value, name, shape)
    _finite(value, name)
    return np.array(value, dtype=np.float64, copy=True)


def _index_domain(shape: tuple[int, ...], orders: int) -> None:
    """Reject source integer products and platform array limits using metadata."""
    t, d, p, z, y, x = shape
    q = 2 * orders - 1
    source_products = (*shape, q, x * y * z, (x + 2) * y * z, d * p * z, q * p, d * orders)
    if any(value > _INT_MAX for value in source_products):
        raise _invalid("images/norders", "dimension or product exceeds signed 32-bit index range")
    # Include byte addressing for the binary64 workspaces and complex128 output.
    platform_sizes = (math.prod(shape) * 8, t * d * q * z * y * (x // 2 + 1) * 16, d * q * p * 8)
    if any(value > np.iinfo(np.intp).max for value in platform_sizes):
        raise _invalid("images/norders", "array size exceeds platform intp index range")


def _raw_samples(images: NDArray[Any], name: str = "images") -> None:
    """Check exact float32 representation against the original sample dtype."""
    _finite(images, name)
    with np.errstate(over="ignore", invalid="ignore"):
        decoded = images.astype(np.float32)
    _finite(decoded, f"{name} float32 representation")
    if images.dtype.kind in "iu":
        # Float-to-integer round trips are safe only inside the original domain.
        # Comparing integer inputs with floats would silently round uint64 values.
        bits = images.dtype.itemsize * 8
        low = 0 if images.dtype.kind == "u" else -(2 ** (bits - 1))
        high = 2**bits if images.dtype.kind == "u" else 2 ** (bits - 1)
        if np.any(decoded < low) or np.any(decoded >= high):
            raise _invalid(name, "samples are not exactly float32 representable")
        restored = decoded.astype(images.dtype)
    else:
        restored = decoded.astype(images.dtype)
    if not np.array_equal(images, restored):
        raise _invalid(name, "samples are not exactly float32 representable")


def build_phase_separation_matrices(
    angles: FloatArray, orders: int, supplied: bool
) -> tuple[FloatArray, FloatArray]:
    """Build phase-separation rows and scalar order-noise variance factors.

    Parameters
    ----------
    angles : numpy.ndarray
        Float64 (direction, phase) angles in radians; no wrapping is applied.
    orders : int
        Retained order count including zero; Q=2*orders-1 must not exceed P.
    supplied : bool
        False selects unnormalized uniform cosine/sine rows. True selects the
        inverse or unweighted left inverse of the scaled forward design.

    Returns
    -------
    rows : numpy.ndarray
        Owned writable float64 (D,Q,P) rows in 0,cos1,sin1,cos2,sin2,... order.
        Uniform rows have no 1/P factor. For supplied phases, the forward
        columns are 1/P, 2*cos(m*angle)/P and 2*sin(m*angle)/P.
    noise : numpy.ndarray
        Independent writable float64 (D,orders) variance factors, not standard
        deviations. Uniform factors are one; supplied factors sum squared
        order rows over phase and divide by P.

    Notes
    -----
    Callers validate finite input shapes/counts. Supplied designs must resolve
    a full-column-rank left inverse; no phase-spacing or condition-number
    cutoff, weighting or regularization is imposed. Inputs remain unchanged.
    See the repository-relative scientific walkthrough:
    docs/architecture/reconstruction-walkthrough.md#explicit-phases-are-a-left-inverse-problem
    """
    directions, phases = angles.shape
    slots = 2 * orders - 1
    rows = np.ones((directions, slots, phases), dtype=np.float64)
    noise = np.ones((directions, orders), dtype=np.float64)
    for m in range(1, orders):
        rows[:, 2 * m - 1] = np.cos(m * angles)
        rows[:, 2 * m] = np.sin(m * angles)
    _finite(rows, "phase matrix")
    if supplied:
        for d in range(directions):
            if np.unique(angles[d]).size < slots:
                raise _invalid("phases_rad", "rank-deficient phase design")
            design = rows[d].T.copy()
            design[:, 0] /= phases
            design[:, 1:] *= 2 / phases
            if slots == phases:
                rows[d] = np.linalg.inv(design)
            else:
                # A = U R gives the same unweighted left inverse R^-1 U.T
                # without squaring the conditioning by forming A.T @ A.
                orthogonal, triangular = np.linalg.qr(design, mode="reduced")
                rows[d] = np.linalg.solve(triangular, orthogonal.T)
            _finite(rows[d], "phase matrix inverse")
            # Check achieved resolution, not phase spacing or numerical rank.
            # gamma_(2P) bounds the roundoff of P products and additions in
            # each observer dot product, using binary64 unit roundoff. Use
            # the normwise scale since factorization couples matrix entries.
            unit_roundoff = np.finfo(np.float64).eps / 2
            gamma = 2 * phases * unit_roundoff / (1 - 2 * phases * unit_roundoff)
            residual = np.abs(rows[d] @ design - np.eye(slots))
            envelope = gamma * (np.abs(rows[d]) @ np.abs(design))
            _finite(residual, "phase inverse residual")
            _finite(envelope, "phase inverse roundoff envelope")
            residual_norm = np.linalg.norm(residual, ord=np.inf)
            # ||I-LA|| < 1 is the Neumann-series inverse-resolution boundary,
            # not a condition-number admission rule or an accuracy guarantee.
            if residual_norm >= 1 or residual_norm > np.linalg.norm(envelope, ord=np.inf):
                raise np.linalg.LinAlgError("Phase inverse failed numerical left-inverse check")
            squares = rows[d] ** 2
            noise[d, 0] = squares[0].sum() / phases
            for m in range(1, orders):
                noise[d, m] = squares[2 * m - 1 : 2 * m + 1].sum() / phases
        _finite(noise, "noise variance factors")
    return rows, noise


def _sine_weights(length: int) -> FloatArray:
    """Use the same argument for reflected pixels so opposite counts cancel."""
    indices = np.arange(length)
    half = np.sin(np.pi * (np.arange((length + 1) // 2) + 0.5) / length)
    return half[np.minimum(indices, length - 1 - indices)]


def apodize_frame_edges_inplace(frame: FloatArray, width: int) -> None:
    """Apodize one frame in place with the selected ordered edge operation.

    Parameters
    ----------
    frame : numpy.ndarray
        Writable float64 (y,x) camera-corrected detector-count samples.
    width : int
        Validated width at most min(y,x). Positive widths add opposite-edge
        differences, -1 multiplies by a half-sample sine window, and 0 or
        values below -1 leave the frame unchanged.

    Notes
    -----
    Returns None and mutates only frame. For positive widths, snapshot the
    y-edge difference, apply top/bottom writes sequentially, then compute the
    x-edge difference from the modified frame. Overlapping strips retain that
    write order; this branch is not a multiplicative window.
    See the repository-relative scientific walkthrough:
    docs/architecture/reconstruction-walkthrough.md#camera-correction-edges-and-equalization
    """
    y, x = frame.shape
    if width == -1:
        frame *= _sine_weights(y)[:, None]
        frame *= _sine_weights(x)[None, :]
    elif width > 0:
        delta = (frame[-1, :] - frame[0, :]) / 2
        weights = 1 - np.sin(np.pi * (np.arange(width) + 0.5) / (2 * width))
        for k, weight in enumerate(weights):
            adjustment = delta * weight
            frame[k, :] += adjustment
            frame[y - 1 - k, :] -= adjustment
        delta = (frame[:, -1] - frame[:, 0]) / 2
        for k, weight in enumerate(weights):
            adjustment = delta * weight
            frame[:, k] += adjustment
            frame[:, x - 1 - k] -= adjustment


def _camera_scales(alpha: float) -> tuple[float, float]:
    """Keep a power-of-two scale on the pixels until the sum is known."""
    # Apply the binary exponent early so even large finite camera maps can
    # be scaled before multiplication. Multiplying each pixel by the remaining
    # significand separately would spoil cancellation in a zero frame sum.
    fraction, exponent = math.frexp(alpha)
    return math.ldexp(0.5, exponent), 2 * fraction


def _subtract_offsets(raw: FloatArray, background: FloatArray, extra: float) -> FloatArray:
    """Retain the low part of the first subtraction when applying an offset."""
    difference = raw - background
    if extra == 0:
        return difference
    # TwoSum on raw and -background. A later offset can cancel the entire
    # rounded difference. Recover the two operands' combined residual.
    part = difference - raw
    residual = difference - part
    np.subtract(raw, residual, out=residual)
    part += background
    residual -= part
    difference -= extra
    difference += residual
    return difference


def _dyadic(value: float) -> int:
    """Express a binary64 camera operand in units of 2**-1074."""
    numerator, denominator = float(value).as_integer_ratio()
    return numerator * ((1 << 1074) // denominator)


class _SineSum:
    """Group exact camera products at the roots of the half-sample window."""

    def __init__(self, shape: tuple[int, ...], pixel_scale: float):
        self.period = 4 * math.lcm(*shape)
        self.divisor = 4 * (1 << 2148) * int(1 / pixel_scale)
        self.groups: dict[int, int] = {}

    def add(self, raw: FloatArray, background: FloatArray, extra: float, slope: FloatArray) -> None:
        """Accumulate one exposure before any subsequent sentinel changes."""
        ny, nx = raw.shape
        sx, sy = self.period // (4 * nx), self.period // (4 * ny)
        offset = _dyadic(extra)
        for y, row in enumerate(raw):
            a = (2 * y + 1) * sy
            for x, value in enumerate(row):
                if not offset and value == background[y, x]:
                    continue
                counts = _dyadic(value) - _dyadic(background[y, x]) - offset
                weight = counts * _dyadic(slope[y, x])
                if not weight:
                    continue
                b = (2 * x + 1) * sx
                # 4 sin(a) sin(b) = 2 cos(a-b) - 2 cos(a+b).
                for turn, sign in ((a - b, 1), (b - a, 1), (a + b, -1), (-a - b, -1)):
                    t = turn % self.period
                    self.groups[t] = self.groups.get(t, 0) + sign * weight

    def __iter__(self) -> Iterator[float]:
        """Evaluate the real sum after removing complete cycles exactly."""
        reduced = _reduce_root_cycles(self.groups, self.period)
        for turn, weight in reduced.items():
            angle = self.period // 4 - min(turn, self.period - turn)
            yield (weight / self.divisor) * math.sin(2 * math.pi * angle / self.period)


def _weighted_product(value: float, weight: float, window: float) -> Iterator[float]:
    """Keep both parts of a camera product through any window multiplication."""
    product = weight * value
    residual = math.fma(weight, value, -product)
    if window == 1:
        yield product
        yield residual
    else:
        for part in (product, residual):
            weighted = window * part
            yield weighted
            yield math.fma(window, part, -weighted)


def _signed_camera_terms(
    raw: FloatArray,
    background: FloatArray,
    extra: float,
    weights: FloatArray,
    tiny: NDArray[np.bool_],
    pixel_scale: float,
    sine: bool,
) -> Iterator[float]:
    """Stream products and their low parts without storing residual planes."""
    ny, nx = raw.shape
    wy, wx = (_sine_weights(ny).tolist(), _sine_weights(nx).tolist()) if sine else ([], [])
    inputs = zip(
        memoryview(raw.ravel()),
        background.flat,
        memoryview(weights.ravel()),
        tiny.flat,
        strict=True,
    )
    for index, (x, b, w, scale_counts) in enumerate(inputs):
        scale = pixel_scale if scale_counts else 1.0
        window = wy[index // nx] * wx[index % nx] if sine else 1.0
        for offset in (float(b), extra):
            if offset:
                difference = x - offset
                residual = math.fsum((x, -offset, -difference))
                if residual:
                    yield from _weighted_product(scale * residual, w, window)
                x = difference
        yield from _weighted_product(scale * x, w, window)


def _camera_products(
    raw: FloatArray,
    background: FloatArray,
    extra: float,
    slope: FloatArray,
    pixel_scale: float,
    width: int,
    *,
    multiple: bool = False,
    sine_sum: _SineSum | None = None,
) -> tuple[FloatArray, Iterable[float] | None]:
    """Correct an owned raw plane and retain the terms of its signed sum."""
    corrected = _subtract_offsets(raw, background, extra)
    # With unit slopes and a single exact subtraction only the common
    # power-of-two scale remains. Both reverse checks make the TwoSum
    # residual identically zero, even for a signed frame.
    exact_difference = (
        width != -1
        and extra == 0
        and np.array_equal(raw - corrected, background)
        and np.array_equal(corrected + background, raw)
    )
    if exact_difference and np.all(slope == 1):
        corrected *= pixel_scale
        return corrected, memoryview(corrected.ravel())
    # Scaling a tiny slope first can underflow even when the final pixel
    # is normal. Apply the exact power of two to the counts in that case.
    with np.errstate(under="ignore"):
        weights = np.multiply(slope, pixel_scale, order="C")
    magnitude = np.abs(weights)
    tiny = magnitude < np.finfo(np.float64).tiny
    if tiny.any():
        np.copyto(weights, slope, where=tiny)
        np.multiply(corrected, pixel_scale, out=corrected, where=tiny)
    corrected *= weights
    _finite(corrected, "camera correction")
    # A single one-sign plane cannot cancel. Multiple off exposures can
    # cancel across planes.
    if not multiple and not corrected.min() < 0 < corrected.max():
        return corrected, None if width == -1 else memoryview(corrected.ravel())
    if width == -1:
        if sine_sum is None:
            # Screen for cancellation using the ordinary summation error
            # scale. Only the exact root reduction can establish a null.
            np.copyto(magnitude, corrected)
            apodize_frame_edges_inplace(magnitude, width)
            peak = max(abs(corrected.min()), abs(corrected.max()))
            if abs(magnitude.sum()) <= np.finfo(float).eps * raw.size**2 * peak:
                sine_sum = _SineSum(raw.shape, pixel_scale)
        if sine_sum is not None:
            sine_sum.add(raw, background, extra, slope)
            return corrected, sine_sum
    if (
        not multiple
        and exact_difference
        and magnitude.min() >= 2.0**-700
        and magnitude.max() <= 2.0**700
    ):
        # Reuse the magnitude buffer for unscaled counts. With at most
        # 24 significant bits, they multiply both parts of a 27+26 bit
        # split exactly. The bounds keep products in [2^-901,2^828]
        # in magnitude or zero, including the low part and binary32 subnormals.
        counts = np.subtract(raw, background, out=magnitude)
        with np.errstate(over="ignore", under="ignore"):
            exact_counts = np.array_equal(counts, counts.astype(np.float32))
        if exact_counts:
            # The corrected frame is independent. Reuse the owned raw and
            # weight arrays for the high and low products consumed by fsum.
            high, low = raw, weights
            np.bitwise_and(
                weights.view(np.uint64), np.uint64(2**64 - 2**26), out=high.view(np.uint64)
            )
            low -= high
            high *= counts
            low *= counts
            return corrected, chain(memoryview(high.ravel()), memoryview(low.ravel()))
    return corrected, _signed_camera_terms(
        raw, background, float(extra), weights, tiny, pixel_scale, width == -1
    )


def _finish_camera_frame(
    frame: FloatArray, width: int, scale: float, terms: Iterable[float] | None
) -> float:
    """Complete scaling and edges in place and return the resulting sum."""
    # Every additive edge update is paired with its exact opposite, even
    # across overlapping strips. The signed sine terms already contain the
    # window, distributed over off exposures by linearity.
    total = None if terms is None else math.fsum(terms) * scale
    frame *= scale
    apodize_frame_edges_inplace(frame, width)
    return math.fsum(memoryview(frame.ravel())) if total is None else total


def _additive_plane(plane: FloatArray) -> bool | None:
    """Certify a sum of a row and column, leaving rounding ties unresolved."""
    # An identical row difference alone is insufficient: a large first
    # column can hide a small mixed signal in the rounded subtraction.
    # Both reverse checks certify a zero TwoSum residual at every pixel.
    with np.errstate(over="ignore", invalid="ignore"):
        pattern = plane[0] - plane[0, 0]
        if not np.array_equal(plane[-1] - plane[-1, 0], pattern):
            return False
        base = plane[:, :1]
        if not np.all(plane - base == pattern):
            return False
        if np.all(plane - pattern == base) and np.all(base + pattern == plane):
            return True
    return None


def _additive_camera(
    raw: FloatArray, background: FloatArray, extra: float, slope: FloatArray, width: int
) -> bool:
    """Check mixed differences of the actual corrected plane before rounding."""
    if width == -1:
        return False
    ny, nx = raw.shape
    if ny == 1:
        return True
    if np.all(slope == slope[0, 0]):
        if slope[0, 0] == 0:
            return True
        # A common slope and additive backgrounds preserve the answer
        # for the raw counts. Unequal rounded differences disprove it.
        state = _additive_plane(raw)
        if state is not None and (
            np.all(background == background[0, 0]) or _additive_plane(background)
        ):
            return state

    # Even nonuniform maps can yield an additive image. The common alpha
    # cancels, so compare exact products in units of 2**-2148.
    offset = _dyadic(extra)

    def corrected(y: int, x: int) -> int:
        counts = _dyadic(raw[y, x]) - _dyadic(background[y, x]) - offset
        return counts * _dyadic(slope[y, x])

    origin = corrected(0, 0)
    # Reject ordinary textured frames before visiting a whole row.
    for y, x in ((ny - 1, nx - 1), (ny // 2, nx // 2)):
        if corrected(y, x) - corrected(y, 0) != corrected(0, x) - origin:
            return False
    for y in range(1, ny):
        first = corrected(y, 0)
        for x in range(1, nx):
            if corrected(y, x) - first != corrected(0, x) - origin:
                return False
    return True


def _repeat_count(lines: FloatArray) -> int:
    """Find the number of identical blocks by removing prime factors of the length."""
    period = remaining = len(lines)
    divisor = 2
    while remaining > 1:
        if divisor * divisor > remaining:
            divisor = remaining
        if remaining % divisor:
            divisor += 1
            continue
        remaining //= divisor
        shorter = period // divisor
        if lines[0, 0] == lines[shorter, 0] and np.array_equal(
            lines[: period - shorter], lines[shorter:period]
        ):
            period = shorter
    return len(lines) // period


def _lateral_transform(
    frames: FloatArray,
    dc: FloatArray | float | None = None,
    additive: NDArray[np.bool_] | None = None,
) -> ComplexArray:
    """Transform each plane, preserving known sums and exact periodic zeros."""
    spectrum = np.fft.rfft2(frames, axes=(-2, -1))
    _finite(spectrum, "lateral transform")
    # Additive edges and equalization preserve f(y,x)=u(y)+v(x). Its
    # transform has no coefficient with both frequency indices nonzero.
    if additive is not None:
        spectrum[additive, 1:, 1:] = 0
    # R identical blocks give a geometric sum of R roots of unity. Only
    # bins divisible by R survive, regardless of their amplitude.
    for index in np.ndindex(frames.shape[:-2]):
        plane, transformed = frames[index], spectrum[index]
        for lines, bins in ((plane, transformed), (plane.T, transformed.T)):
            repeats = _repeat_count(lines)
            if repeats > 1:
                bins[np.arange(len(bins)) % repeats != 0] = 0
    if dc is not None:
        spectrum[..., 0, 0] = dc
    return spectrum


def _separate_into(
    result: ComplexArray, spectrum: ComplexArray, rows: FloatArray, *, uniform: bool
) -> None:
    """Consume the phase spectra, leaving the stored raw x endpoint unseparated."""
    result[..., -1] = spectrum[: len(rows), ..., -1]
    raw, separated = spectrum[..., :-1], result[..., :-1]
    if uniform and len(rows) > 1:
        separated[0] = raw.sum(axis=0)
        # Each side row sums the nontrivial roots of unity to zero. Subtract
        # the common first exposure before multiplying by rounded trig values.
        raw[1:] -= raw[0]
        np.einsum("qp,p...->q...", rows[1:, 1:], raw[1:], out=separated[1:])
    else:
        np.einsum("qp,p...->q...", rows, raw, out=separated)


def prepare_bands(
    images: Any,
    *,
    dxy_um: Any,
    dz_um: Any,
    norders: Any,
    background: Any,
    lateral_zoom: Any,
    axial_zoom: Any,
    flatfield_slope: Any = None,
    exposure_background: Any = None,
    phases_rad: Any = None,
    edge_pixels: Any = 10,
    equalize: Any = True,
    equalize_z: Any = False,
    equalize_time: Any = False,
) -> PreparedBands:
    """Prepare decoded detector exposures as native 3D phase quadratures.

    Parameters
    ----------
    images : numpy.ndarray
        Exact finite-float32 samples in (time, direction, phase, z, y, x) order.
        The axial length is at least two; the x length is positive and even.
    dxy_um, dz_um : real scalar
        Positive detector pitches in micrometres.
    norders : int
        Retained orders including zero; 2*norders-1 must not exceed phases.
    background : real scalar or numpy.ndarray
        Background counts, scalar or a (y, x) map.
    lateral_zoom, axial_zoom : int
        Positive future sampling factors used here only in the input scale.
    flatfield_slope : numpy.ndarray, optional
        Multiplicative dimensionless (y, x) map; defaults to ones.
    exposure_background : numpy.ndarray, optional
        Extra background counts in (time, direction, phase, z) order.
    phases_rad : numpy.ndarray, optional
        Declared (direction, phase) angles in radians. None selects uniform rows.
    edge_pixels : int, optional
        Edge width, -1 for a half-sample sine window, or below -1 for bypass.
    equalize, equalize_z, equalize_time : bool, optional
        Enable frame-sum equalization and share its anchor across z or time.

    Returns
    -------
    PreparedBands
        Owned writable arrays, settings and source identity. Quadratures have
        shape (time, direction, 2*norders-1, z, y, x//2+1) and complex128 dtype.
        The stored lateral Nyquist slots retain raw phase identity, then undergo
        the axial forward transform with every other stored sample.

    Raises
    ------
    SimreconError
        Invalid input, unresolved factorization or nonfinite numerical operation.
    MemoryError
        Array allocation fails. Caller interruption also propagates unchanged.

    Notes
    -----
    Implements the CE02 mathematical mapping, not bitwise C rounding. Inputs
    remain unchanged. Correction is alpha*slope*(raw-background-extra), with
    alpha=1/(X*Y*Z*lateral_zoom**2*axial_zoom*D). Frame sums follow edge handling;
    equalization uses direction0/phase0 pre-equalization sums, sharing z/time
    only when selected. Signed nonzero divisors are valid.
    Both forward transforms use negative-exponential unnormalized sums and
    first-sample origins. Stored x bins are nonnegative; unshifted y/z labels
    use the positive even Nyquist convention. Separation excludes x=X/2.
    See the repository-relative scientific walkthrough:
    docs/architecture/reconstruction-walkthrough.md#axes-units-and-fourier-conventions
    No estimation, resampling or reconstruction is performed.
    """
    if not issubclass(type(images), np.ndarray):
        raise _invalid("images", "must be a NumPy array")
    images = np.asarray(images)
    if images.ndim != 6:
        raise _invalid("images", "must be a six-dimensional NumPy array")
    shape = images.shape
    t_count, directions, phases, z_count, y, x = shape
    if any(n <= 0 for n in shape) or z_count < 2 or x < 2 or x % 2:
        raise _invalid("images", "positive axes, Z >= 2 and even X >= 2 are required")
    orders = _integer(norders, "norders")
    lateral = _integer(lateral_zoom, "lateral_zoom")
    axial = _integer(axial_zoom, "axial_zoom")
    width = _integer(edge_pixels, "edge_pixels", positive=False)
    _index_domain(shape, orders)
    slots = 2 * orders - 1
    if slots > phases:
        raise _invalid("norders", "2*norders-1 must not exceed phase count")
    if int(np.float32(lateral)) != lateral:
        raise _invalid("lateral_zoom", "must be exactly float32 representable")
    if width > min(x, y):
        raise _invalid("edge_pixels", "width exceeds lateral dimensions")
    pitch_xy = _real(dxy_um, "dxy_um", positive=True)
    pitch_z = _real(dz_um, "dz_um", positive=True)
    for name, flag in (
        ("equalize", equalize),
        ("equalize_z", equalize_z),
        ("equalize_time", equalize_time),
    ):
        if not issubclass(type(flag), (bool, np.bool_)):
            raise _invalid(name, "must be a boolean")
    _array_metadata(images, "images", shape)
    _raw_samples(images)
    camera_background = (
        _array(background, "background", (y, x))
        if issubclass(type(background), np.ndarray)
        else np.full((y, x), _real(background, "background"), dtype=np.float64)
    )
    slope = (
        np.ones((y, x), dtype=np.float64)
        if flatfield_slope is None
        else _array(flatfield_slope, "flatfield_slope", (y, x))
    )
    extra = (
        np.zeros(shape[:4], dtype=np.float64)
        if exposure_background is None
        else _array(exposure_background, "exposure_background", shape[:4])
    )
    supplied = phases_rad is not None
    angles = (
        _array(phases_rad, "phases_rad", (directions, phases))
        if supplied
        else np.tile(2 * np.pi * np.arange(phases) / phases, (directions, 1)).copy()
    )
    alpha = 1 / (x * y * z_count * lateral**2 * axial * directions)
    if not math.isfinite(alpha) or alpha <= 0:
        raise _invalid("input scale", "zero or nonfinite numerical alpha")
    pixel_scale, sum_scale = _camera_scales(alpha)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            rows, noise = build_phase_separation_matrices(angles, orders, supplied)
            frames = np.empty(shape, dtype=np.float64)
            sums = np.empty(shape[:4], dtype=np.float64)
            additive = np.empty(shape[:4], dtype=np.bool_)
            events: list[tuple[int, int, int, int]] = []
            for t in range(t_count):
                for d in range(directions):
                    for z in range(z_count):
                        for p in range(phases):
                            raw = np.array(
                                images[t, d, p, z], dtype=np.float64, copy=True, order="C"
                            )
                            # The corner sentinel changes owned camera maps for
                            # every later load in t,d,z,p order, not just this frame.
                            if raw[-1, -1] == -1:
                                raw[-1, -1] = raw[-1, -2]
                                camera_background[-1, -1] = camera_background[-1, -2]
                                slope[-1, -1] = 1
                                events.append((t, d, z, p))
                            additive[t, d, p, z] = _additive_camera(
                                raw, camera_background, extra[t, d, p, z], slope, width
                            )
                            frame, terms = _camera_products(
                                raw, camera_background, extra[t, d, p, z], slope, pixel_scale, width
                            )
                            sums[t, d, p, z] = _finish_camera_frame(frame, width, sum_scale, terms)
                            del terms
                            _finite(frame, "edge operation")
                            frames[t, d, p, z] = frame
            _finite(sums, "frame sums")
            gains = np.ones(shape[:4], dtype=np.float64)
            if equalize:
                if np.any(sums == 0):
                    raise _invalid("equalization sums", "zero divisor")
                for t in range(t_count):
                    for z in range(z_count):
                        anchor = sums[0 if equalize_time else t, 0, 0, 0 if equalize_z else z]
                        gains[t, :, :, z] = anchor / sums[t, :, :, z]
                _finite(gains, "equalization gains")
                frames *= gains[..., None, None]
                _finite(frames, "equalization operation")
            quadratures = np.empty(
                (t_count, directions, slots, z_count, y, x // 2 + 1), dtype=np.complex128
            )
            for t in range(t_count):
                for d in range(directions):
                    dc = sums[t, d]
                    if equalize:
                        dc = sums[0 if equalize_time else t, 0, 0, : 1 if equalize_z else z_count]
                    lateral_fft = _lateral_transform(frames[t, d], dc, additive[t, d])
                    separated = np.empty((slots, z_count, y, x // 2 + 1), dtype=np.complex128)
                    _separate_into(separated, lateral_fft, rows[d], uniform=not supplied)
                    _finite(separated, "phase separation transform")
                    axial_fft = np.fft.fft(separated, axis=1)
                    _finite(axial_fft, "axial transform")
                    quadratures[t, d] = axial_fft
    except (FloatingPointError, OverflowError, np.linalg.LinAlgError) as error:
        raise SimreconError(
            "preparation-numerical", f"Numerical preparation failure: {error}"
        ) from error
    return PreparedBands(
        quadratures=quadratures,
        noise_variance_factors=noise,
        separation_matrices=rows,
        phase_angles_rad=angles,
        frame_sums=sums,
        equalization_gains=gains,
        background_after=camera_background,
        slope_after=slope,
        sentinel_frames=tuple(events),
        input_shape=shape,
        input_scale=alpha,
        dxy_um=pitch_xy,
        dz_um=pitch_z,
        lateral_zoom=lateral,
        axial_zoom=axial,
        edge_pixels=width,
        equalize=bool(equalize),
        equalize_z=bool(equalize_z),
        equalize_time=bool(equalize_time),
        phase_policy="supplied" if supplied else "uniform",
    )
