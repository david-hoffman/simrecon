"""Known-parameter SVN307 native filtering and sampled real-space assembly.

The default path evaluates the selected procedure in binary64. Explicit single
precision dispatches to ``single_known``. Neither path estimates parameters or
qualifies a historical compiled reconstruction runtime.

Filter native detector frequencies before relocating carriers. Side bands use
the positive harmonic E+iO and an all-axis conjugate-reflected negative partner.
Assembly applies an unnormalized positive-exponential inverse and a positive
carrier ramp, retaining signed real samples. The equations and literal traversal
are specified in ``docs/contracts/c-equivalence-known-parameters-v1.md``. See
``docs/architecture/reconstruction-walkthrough.md#filter-the-native-bands`` and
``docs/architecture/reconstruction-walkthrough.md#assemble-the-signed-image``
for the corresponding conventions.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from math import asin, atan2, ceil, cos, hypot, isfinite, sin, sqrt, tan, trunc
from numbers import Real
from typing import Any, Literal, cast, overload

import numpy as np
from numpy.typing import NDArray
from scipy.fft import ifftn

import simrecon

from ..acquisition.layout import _COMPACT_CAPTURE, ModeEvent, _capture_policy, _optics_value, event
from ..acquisition.layout import integer as _acquisition_integer
from ..acquisition.layout import scalar as _acquisition_scalar
from ..acquisition.modes import (
    AcquisitionBands,
    _CompactBands,
    validate_downstream_bands,
)
from ..acquisition.preparation import _REFERENCE as _BAND_REFERENCE
from ..acquisition.preparation import PreparedBands, _is_integer_scalar
from ..models import SimreconError
from ..optical_transfer import (
    OpticalTransfer,
    OtfError,
    _sample_transfer,
    _Transfer,
    validate_optical_transfer,
)

_F64 = NDArray[np.float64]
_C128 = NDArray[np.complex128]
_I64 = NDArray[np.int64]
_INT_MAX = 2**31 - 1
_INTP_MAX = int(np.iinfo(np.intp).max)
_F32_MAX = float(np.finfo(np.float32).max)
_REFERENCE = (
    _BAND_REFERENCE[1],
    _BAND_REFERENCE[2],
    _BAND_REFERENCE[0],
    *_BAND_REFERENCE[3:],
)


class ReconstructionError(SimreconError):
    """Invalid known-parameter input or undefined reconstruction operation."""

    direction_index: int | None = None

    def __init__(self, message: str):
        super().__init__("reconstruction-domain", message)


@dataclass(frozen=True)
class KnownReconstruction:
    """Owned read-only signed image, filtered bands and resolved parameters.

    Image axes are (time, z, y, x). Coordinates are in micrometres; supplied
    fundamental carriers are in cycles per micrometre. Image values retain
    the upstream detector-count scale, without gain fitting or positivity.
    """

    image: _F64
    filtered_quadratures: _C128
    x_um: _F64
    y_um: _F64
    z_um: _F64
    carriers_cyc_um: _F64
    modulation: _C128
    radial_cutoff_cyc_um: float
    axial_cutoffs_bins: _I64
    resolved_settings: tuple[tuple[str, Any], ...]
    mode_trace: tuple[ModeEvent, ...] = ()
    source_revision: str = "SVN307"
    reference_sha256: tuple[tuple[str, str], ...] = _REFERENCE


@contextmanager
def _operation(*, direction: int | None = None) -> Iterator[None]:
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            yield
    except ReconstructionError as error:
        if direction is not None:
            error.direction_index = direction
        raise
    except Exception as cause:
        error = ReconstructionError(f"reconstruction operation failed: {cause}")
        error.direction_index = direction
        raise error from cause


def _integer(value: Any, name: str, minimum: int = 1) -> int:
    if not _is_integer_scalar(value):
        raise ReconstructionError(f"{name} must be an integer")
    result = int(value)
    if not minimum <= result <= _INT_MAX:
        raise ReconstructionError(f"{name} exceeds positive signed32 representation")
    return result


def _scalar(value: Any, name: str, *, positive: bool = False) -> float:
    kind = type(value)
    if not issubclass(kind, Real) or issubclass(kind, (bool, np.bool_, np.timedelta64)):
        raise ReconstructionError(f"{name} must be a real scalar")
    # Extract without losing value: narrow floats widen, integers avoid fixed-width
    # abs overflow, and longdouble retains its precision. Check before float().
    if issubclass(kind, np.generic):
        value = np.generic.item(value)
    magnitude: Any = abs(value)
    if magnitude > _F32_MAX:
        raise ReconstructionError(f"{name} exceeds float32 magnitude")
    result = float(value)
    if not isfinite(result) or (positive and result <= 0):
        raise ReconstructionError(f"{name} must be finite" + (" and positive" if positive else ""))
    return result


def _finite(value: Any, name: str) -> None:
    if not np.isfinite(value).all():
        raise ReconstructionError(f"{name} contains nonfinite or unresolved arithmetic")


def _positive(value: float, name: str) -> float:
    if not isfinite(value) or value <= 0:
        raise ReconstructionError(f"{name} must remain finite and positive")
    return value


def _extent(shape: tuple[int, ...], itemsize: int) -> None:
    """Check positive native dimensions and exact allocation-byte arithmetic."""
    extent = itemsize
    for dimension in reversed(shape):
        if not 0 < dimension <= _INTP_MAX:
            raise ReconstructionError("array dimension exceeds native representation")
        extent *= dimension
        if extent > _INTP_MAX:
            raise ReconstructionError(
                "array shape/strides/byte extent exceeds native representation"
            )


def _source_extent(value: int, limit: int, name: str) -> None:
    if not 0 < value <= limit:
        raise ReconstructionError(f"{name} exceeds source integer/byte representation")


def _parameter_array(value: Any, name: str, shape: tuple[int, ...], *, complex_ok: bool) -> Any:
    value = np.asarray(value) if issubclass(type(value), np.ndarray) else None
    if value is None or value.shape != shape:
        raise ReconstructionError(f"{name} must be a NumPy array of shape {shape}")
    dtype = value.dtype
    valid = (
        (dtype.kind in "iu" and dtype.itemsize in (1, 2, 4, 8))
        or (dtype.char in "efd" and dtype.itemsize in (2, 4, 8))
        or (complex_ok and dtype.char in "FD" and dtype.itemsize in (8, 16))
    )
    if not valid:
        raise ReconstructionError(
            f"{name} requires a standard {'real/complex' if complex_ok else 'real'} dtype"
        )
    _extent(shape, 16 if complex_ok else 8)
    _finite(value, name)
    result = np.array(value, dtype=np.complex128 if complex_ok else np.float64, copy=True)
    if (np.abs(result.real) > _F32_MAX).any() or (np.abs(result.imag) > _F32_MAX).any():
        raise ReconstructionError(f"{name} components exceed float32 magnitude")
    return result


@dataclass(frozen=True)
class _Grid:
    shape: tuple[int, ...]
    orders: int
    lateral: int | float
    axial: int
    dxy: float
    dz: float
    scale: float
    mode: str = "3d"

    @property
    def output_shape(self) -> tuple[int, int, int]:
        z, y, x = self.shape[3:]
        return self.axial * z, int(self.lateral * y), int(self.lateral * x)


def _validate_bands(bands: Any) -> tuple[_Grid, _C128, _F64]:
    """Return the actual arrays checked here, even for subclassed records."""
    if issubclass(type(bands), AcquisitionBands) or (
        _COMPACT_CAPTURE.get() and isinstance(bands, _CompactBands)
    ):
        used = validate_downstream_bands(cast(AcquisitionBands, bands))
        shape = used.shape
        for sh, size in (((shape[1], 2), 8), ((shape[1], used.orders), 16), (shape[3:], 16)):
            _extent(sh, size)
        grid = _Grid(
            shape, used.orders, used.lateral, used.axial, used.dxy, used.dz, used.scale, used.mode
        )
        return grid, used.quadratures, used.noise
    if not issubclass(type(bands), PreparedBands):
        raise ReconstructionError("bands must be a PreparedBands or AcquisitionBands record")
    input_shape = bands.input_shape
    if not issubclass(type(input_shape), tuple) or len(input_shape) != 6:
        raise ReconstructionError("bands input_shape must contain six dimensions")
    shape = tuple(_integer(n, "bands dimension") for n in input_shape)
    t, d, p, z, y, x = shape
    if z < 2 or x < 2 or x % 2:
        raise ReconstructionError("bands require Z>=2 and even X>=2")
    q = bands.quadratures
    q = np.asarray(q) if issubclass(type(q), np.ndarray) else None
    if q is None or q.ndim != 6 or q.dtype != np.complex128:
        raise ReconstructionError("bands quadratures must be complex128 with six axes")
    slots = q.shape[2]
    orders = (slots + 1) // 2
    if orders < 2 or slots % 2 != 1 or slots > p:
        raise ReconstructionError("bands require at least two orders and odd Q<=P")
    if q.shape != (t, d, slots, z, y, x // 2 + 1):
        raise ReconstructionError("bands quadratures disagree with input_shape")
    noise = bands.noise_variance_factors
    noise = np.asarray(noise) if issubclass(type(noise), np.ndarray) else None
    if noise is None or noise.dtype != np.float64 or noise.shape != (d, orders):
        raise ReconstructionError("bands noise_variance_factors must be float64 (D,O)")
    lateral = _integer(bands.lateral_zoom, "lateral_zoom")
    axial = _integer(bands.axial_zoom, "axial_zoom")
    if int(np.float32(lateral)) != lateral:
        raise ReconstructionError("lateral_zoom must have exact float32 representation")
    grid = _Grid(
        shape,
        orders,
        lateral,
        axial,
        _acquisition_scalar(bands.dxy_um, "dxy_um", positive=True),
        _acquisition_scalar(bands.dz_um, "dz_um", positive=True),
        _acquisition_scalar(bands.input_scale, "input_scale", positive=True),
    )
    oz, oy, ox = grid.output_shape
    for name, count in (
        ("native volume", x * y * z),
        ("native half volume", (x // 2 + 1) * y * z),
        ("direction/order product", d * orders),
        ("quadrature/phase product", slots * p),
        ("output X", ox),
        ("output Y", oy),
        ("output Z", oz),
        ("output plane", ox * oy),
        ("output volume", ox * oy * oz),
    ):
        _source_extent(count, _INT_MAX, name)
    # Actual storage widths dominate the five historical allocation expressions:
    # native/output complex128 use 16 rather than 8 bytes, the image uses 8
    # rather than 4, the lookup plane uses 16 rather than 4, and orders use 8.
    # All dimensions/products here are Python integers; no byte-only signed32
    # or unsigned32 ceiling is needed in addition to these native extent checks.
    for array_shape, itemsize in (
        (q.shape, 16),
        (noise.shape, 8),
        ((d, 2), 8),
        ((d, orders), 16),
        ((z, y, x), 16),
        (grid.output_shape, 16),
        ((t, oz, oy, ox), 8),
        ((oy, ox), 16),
        ((ox,), 8),
        ((oy,), 8),
        ((oz,), 8),
        ((orders,), 8),
    ):
        _extent(array_shape, itemsize)
    expected_scale = 1 / (x * y * z * lateral**2 * axial * d)
    if grid.scale != expected_scale:
        raise ReconstructionError("bands input_scale disagrees with CE02 normalization")
    if bands.source_revision != "SVN307" or bands.reference_sha256 != _BAND_REFERENCE:
        raise ReconstructionError("bands source identity is invalid")
    _finite(q, "bands quadratures")
    _finite(noise, "bands noise_variance_factors")
    if (noise <= 0).any():
        raise ReconstructionError("bands noise_variance_factors must be positive")
    return grid, q, noise


def wrap_angle_once(angle: float) -> float:
    """Apply at most one full-turn correction to a sector angle.

    Parameters
    ----------
    angle : float
        Angle in radians, constructed from the carrier-sector boundaries.

    Returns
    -------
    float
        Angle after the selected single correction across either pi boundary.
    """
    if angle > np.pi:
        return angle - 2 * np.pi
    if angle < -np.pi:
        return angle + 2 * np.pi
    return angle


def angle_in_sector(angle: float, first: float, second: float) -> bool:
    """Test the selected open-left, closed-right angular sector.

    Parameters
    ----------
    angle, first, second : float
        Query and sector-boundary angles in radians.

    Returns
    -------
    bool
        Whether the query satisfies the literal short/wrapped-sector branches.
    """
    lo, hi = min(first, second), max(first, second)
    if hi - lo < np.pi / 2:
        return angle > lo and angle <= hi
    return (angle > 0 and angle > hi and angle - 2 * np.pi <= lo) or (
        angle < 0 and angle <= lo and angle + 2 * np.pi > hi
    )


class _PreciseTaper:
    """Precompute carrier sectors and evaluate precise 2D taper intersections.

    Lateral carriers and circle radii use cycles per micrometre. Sector selection
    and circle-intersection domains follow the precise mode in
    ``docs/contracts/c-equivalence-acquisition-modes-v1.md#91-complete-precise-boundary-procedure-and-unsafe-origin-disposition``.
    """

    def __init__(
        self, carriers: _F64, orders: int, radius: float, trace: list[ModeEvent], time: int
    ):
        self.carriers, self.orders, self.radius = carriers, orders, radius
        self.trace, self.time = trace, time
        directions = len(carriers)
        angles = []
        for direction, (x, y) in enumerate(carriers):
            with _operation(direction=direction):
                if x == 0 and y == 0:
                    raise ReconstructionError(
                        "precise precompute: undefined zero carrier polar angle"
                    )
                angles.append(np.pi if y == 0 and x < 0 else atan2(y, x))
        starts = [angle - np.pi / (2 * directions) for angle in angles]
        self.boundaries = [wrap_angle_once(v) for v in (*starts, *(v + np.pi for v in starts))]
        _finite(self.boundaries, "precise sector boundaries")
        event(
            trace,
            "sector-boundaries",
            time,
            0,
            carrier_angles_rad=np.array(angles),
            boundary_angles_rad=np.array(self.boundaries),
        )

    def find_next_sector_boundary(self, direction: int) -> float:
        """Find the stored boundary nearest the next nominal sector start.

        Parameters
        ----------
        direction : int
            Index of the carrier direction whose sector is being extended.

        Returns
        -------
        float
            Boundary angle in radians; strict improvement retains the first tie.
        """
        target = self.boundaries[direction] + np.pi / len(self.carriers)
        best, saved = 2 * np.pi, direction
        for j, boundary in enumerate(self.boundaries):
            difference = wrap_angle_once(target - boundary)
            if abs(difference) < best:
                best, saved = abs(difference), j
        return self.boundaries[saved]

    def normalized_object_radius(self, x: float, y: float, direction: int) -> float:
        """Divide an object-frequency radius by its selected circle intersection.

        Parameters
        ----------
        x, y : float
            Shifted lateral object-frequency coordinates, cycles per micrometre.
        direction : int
            Self direction recorded in the precise-query event.

        Returns
        -------
        float
            Dimensionless radius for the later cosine or power taper.

        Raises
        ------
        ReconstructionError
            If the polar angle, sector, discriminant or intersection is undefined.
        """
        if x == 0 and y == 0:
            raise ReconstructionError("precise taper: undefined zero object-frequency polar angle")
        angle = np.pi if y == 0 and x < 0 else atan2(y, x)
        next_boundaries = [self.find_next_sector_boundary(d) for d in range(len(self.carriers))]
        selected = None
        for d, boundary in enumerate(next_boundaries):
            if angle_in_sector(angle, self.boundaries[d], boundary) or angle_in_sector(
                angle, self.boundaries[d + len(self.carriers)], wrap_angle_once(boundary + np.pi)
            ):
                selected = d
                break
        if selected is None:
            raise ReconstructionError("precise taper sector leaves uninitialized intersection")
        x0, y0 = (self.orders - 1) * self.carriers[selected]
        k = tan(angle)
        v, denominator = x0 + k * y0, 1 + k * k
        discriminant = v * v - denominator * (x0 * x0 + y0 * y0 - self.radius * self.radius)
        _finite((k, v, denominator, discriminant), "precise tangent/intersection")
        if discriminant < 0:
            raise ReconstructionError("precise taper has negative discriminant")
        root = sqrt(discriminant)
        plus, minus = (v + root) / denominator, (v - root) / denominator
        limit = max(hypot(plus, k * plus), hypot(minus, k * minus))
        _positive(limit, "precise intersection limit")
        rho = hypot(x, y) / limit
        _finite(rho, "precise rho")
        event(
            self.trace,
            "precise-query",
            self.time,
            direction,
            object_frequency_xy=np.array([x, y]),
            angle_rad=float(angle),
            next_boundaries=np.array(next_boundaries),
            selected_direction=selected,
            discriminant=float(discriminant),
            limit=float(limit),
            rho=float(rho),
        )
        return rho


@dataclass(frozen=True)
class _Filter:
    """Native-frequency filter inputs, preserving direction/order weight ownership.

    Frequency steps and radii use cycles per micrometre; axial cutoffs are integer
    Fourier-bin labels. This record holds inputs rather than relocated spectra.
    """

    transfer: _Transfer
    carriers: _F64
    amplitudes: _C128
    inverse_noise: _F64
    dx: float
    dy: float
    dzf: float
    radius: float
    cutoffs: tuple[int, ...]
    taper_radius: float
    suppression_radius: float
    wiener_square: float
    suppress: bool
    dampen: bool
    omit: bool
    omit_kz0: bool
    cosine: bool
    power_exponent: float | None = None
    precise: _PreciseTaper | None = None
    overlaps: bool = True

    def inverse_noise_weight(self, direction: int, order: int, radius: float, z: int) -> float:
        """Apply the ordered suppression, center damping and omission branches.

        Parameters
        ----------
        direction, order : int
            Direction and nonnegative order selecting the inverse noise variance.
        radius : float
            Native lateral radius in cycles per micrometre, including in suppression.
        z : int
            Signed axial Fourier-bin label, evaluated even for other-order weights.

        Returns
        -------
        float
            Weight g used once in the numerator and each matching power term.

        Notes
        -----
        The equations are in
        ``docs/contracts/c-equivalence-known-parameters-v1.md#support-weights-and-taper``.
        The outer suppression radius gates application; it does not normalize the physical radius.
        Damping precedes omission here; assembly separately obeys center omission.
        """
        value = float(self.inverse_noise[direction, order])
        if (
            self.suppress
            and radius <= self.suppression_radius
            and (order != 0 or (not self.dampen and not self.omit))
        ):
            value *= 1 / (1 + 1000 / (radius * radius + 0.2))
        elif order == 0 and self.dampen:
            if self.cutoffs[0] == 0:
                raise ReconstructionError("dampen_order0 evaluates division by zero axial cutoff")
            value *= (radius / self.radius) ** 2 + abs(z / self.cutoffs[0]) ** 3
        elif order == 0 and self.omit:
            value = 0.0
        if order == 0 and z == 0 and self.omit_kz0:
            value = 0.0
        _finite(value, "damping weight")
        return value

    def sample_native_transfer(self, order: int, x: float, y: float, z: int) -> complex:
        """Sample the accepted transfer at a native detector-frequency coordinate.

        Parameters
        ----------
        order : int
            Nonnegative transfer order, including for signed-overlap power terms.
        x, y : float
            Lateral frequency coordinates in cycles per micrometre.
        z : int
            Signed axial bin, converted by the stored axial frequency step.

        Returns
        -------
        complex
            Interpolated transfer value from the accepted CE03 sampler.

        Raises
        ------
        ReconstructionError
            If the actually accessed transfer stencil is invalid.
        """
        # Do not skip the accepted sampler when a later multiplier is zero.
        try:
            return complex(
                _sample_transfer(self.transfer, x, y, z, dkz_cyc_um=self.dzf, order=order).item()
            )
        except OtfError as error:
            raise ReconstructionError(f"transfer sampling failed: {error}") from error

    def native_filter_scale(
        self, direction: int, order: int, x: float, y: float, z: int
    ) -> complex:
        """Evaluate the native overlap quotient and shifted-frequency taper.

        Parameters
        ----------
        direction, order : int
            Self direction and nonnegative harmonic order.
        x, y : float
            Native detector-frequency coordinates, cycles per micrometre.
        z : int
            Signed axial Fourier-bin label, shared by all overlap samples.

        Returns
        -------
        complex
            T*g*conj(H)/denominator, with conj(amplitude) for side orders.

        Notes
        -----
        ``docs/contracts/c-equivalence-known-parameters-v1.md#support-weights-and-taper``
        defines K=k+m*carrier and the matching other-native coordinate q=K-n*carrier.
        See also ``docs/architecture/reconstruction-walkthrough.md#filter-the-native-bands``.
        Sum signed-order powers
        before adding the squared Wiener parameter. Taper acts after division
        at K, while the numerator transfer and weight are evaluated at native k.
        """
        h = self.sample_native_transfer(order, x, y, z)
        g = self.inverse_noise_weight(direction, order, hypot(x, y), z)
        amplitude = complex(self.amplitudes[direction, order])
        denominator = abs(h) ** 2 * abs(amplitude) ** 2 * g
        object_x = x + order * float(self.carriers[direction, 0])
        object_y = y + order * float(self.carriers[direction, 1])
        # Keep signed-order traversal and accumulation order; self was added first.
        for other in range(self.carriers.shape[0]):
            for signed_order in range(1 - self.amplitudes.shape[1], self.amplitudes.shape[1]):
                if (other, signed_order) == (direction, order):
                    continue
                if not self.overlaps and not (order == 0 and signed_order == 0):
                    continue
                qx = object_x - signed_order * float(self.carriers[other, 0])
                qy = object_y - signed_order * float(self.carriers[other, 1])
                radius = hypot(qx, qy)
                _finite(radius, "overlap frequency")
                # Other support is strict and has no additional axial-cutoff test.
                if radius < self.radius:
                    m = abs(signed_order)
                    other_h = self.sample_native_transfer(m, qx, qy, z)
                    other_g = self.inverse_noise_weight(other, m, radius, z)
                    denominator += (
                        abs(other_h) ** 2 * abs(complex(self.amplitudes[other, m])) ** 2 * other_g
                    )
        denominator += self.wiener_square
        _positive(denominator, "filter denominator")
        scale = g * h.conjugate() / denominator
        if self.cosine or self.power_exponent is not None:
            if self.precise is not None and self.cutoffs[1] <= 0:
                rho = self.precise.normalized_object_radius(object_x, object_y, direction)
            else:
                rho = hypot(object_x, object_y) / self.taper_radius
                if self.cutoffs[1] > 0:
                    rho = hypot(rho, abs(z) / self.cutoffs[1])
            _finite(rho, "taper radius")
            rho = min(rho, 1.0)
            if self.cosine:
                scale *= cos((np.pi / 2) * rho)
            else:
                assert self.power_exponent is not None
                if rho == 1 and self.power_exponent < 0:
                    raise ReconstructionError("negative power taper at zero base is singular")
                scale *= (1 - rho) ** self.power_exponent
        if order:
            scale *= amplitude.conjugate()
        _finite(scale, "native filter scale")
        return scale


def calculate_native_support(
    grid: _Grid, carriers: _F64, wavelength: int, na: float, immersion: float, dzf: float
) -> tuple[float, tuple[int, ...]]:
    """Resolve the radial support and independently clipped axial order cutoffs.

    Parameters
    ----------
    grid : _Grid
        Native shape, retained orders and detector spacings in micrometres.
    carriers : numpy.ndarray
        Fundamental (kx, ky), shape (direction, 2), cycles per micrometre.
    wavelength : int
        Emission wavelength in nanometres.
    na, immersion : float
        Numerical aperture and immersion refractive index.
    dzf : float
        Axial frequency step in cycles per micrometre.

    Returns
    -------
    float
        Radial cutoff in cycles per micrometre, limited by lateral Nyquist.
    tuple of int
        Per-order axial cutoffs in bins after ceiling, truncation and clipping.

    Notes
    -----
    See ``docs/contracts/c-equivalence-known-parameters-v1.md#support-weights-and-taper``.
    The carrier asin domains are
    checked even though ordinary filtering does not use the resulting angles.
    The last side order uses its own cutoff rule, including when only two orders
    are retained; do not replace these with a common axial limit.
    """
    le = (wavelength / immersion) / 1000
    lx = 0.88 * le
    theta = asin(na / immersion)
    with _operation(direction=0):
        b = hypot(float(carriers[0, 0]), float(carriers[0, 1]))
        for argument in (b * lx / 2, b * lx / 2 - 0.1 * sin(theta)):
            if not isfinite(argument) or not -1 <= argument <= 1:
                raise ReconstructionError("carrier asin argument is outside its real domain")
            asin(argument)
    radius = _positive(min(2 * na / (wavelength / 1000), 1 / (2 * grid.dxy)), "radial cutoff")
    cutoff = ((1 - cos(theta)) / le) / dzf
    _finite(cutoff, "axial cutoff")
    c0 = ceil(cutoff)
    cuts = [c0, *[trunc((1 + le / lx) * c0) for _ in range(grid.orders - 2)], trunc(1.3 * c0)]
    for c in cuts:
        if not 0 <= c <= _INT_MAX:
            raise ReconstructionError("axial cutoff exceeds source signed32 integer representation")
    limit = grid.shape[3] // 2
    return radius, tuple(max(limit - 1, 0) if c >= limit else c for c in cuts)


def filter_native_quadratures(original: _C128, grid: _Grid, filtering: _Filter) -> _C128:
    """Filter native positive harmonics and recombine their half-stored pair.

    Parameters
    ----------
    original : numpy.ndarray
        Complex E/O half-storage, axes (time, direction, slot, z, y, half-x).
    grid : _Grid
        Native full shape and retained-order geometry.
    filtering : _Filter
        Native support and quotient inputs for the supplied time slice.

    Returns
    -------
    numpy.ndarray
        Owned filtered quadratures with the original shape and slot convention.

    Notes
    -----
    ``docs/contracts/c-equivalence-known-parameters-v1.md#literal-native-traversal-conjugate-partners-and-odd-height-quirk``
    defines F(k)=W(k)*(E(k)+i*O(k)), n=conj(F(-k)), E'=(F+n)/2 and
    O'=(F-n)/(2i). Reflection includes z, y and x. Read the original coefficients
    throughout; filtering precedes carrier relocation.
    See
    ``docs/architecture/reconstruction-walkthrough.md#filtering-and-reconstruction-of-the-quadrature-pair``.
    """
    filtered = original.copy()
    _filter_native_quadratures_into(original, grid, filtering, filtered)
    return filtered


def _filter_native_quadratures_into(
    original: _C128, grid: _Grid, filtering: _Filter, filtered: _C128
) -> None:
    """Filter into a nonoverlapping destination initialized from the original."""
    tcount, directions, _, zsize, ysize, _ = original.shape
    xsize = grid.shape[-1]
    # This literal range omits one odd-Y row and is empty for Y=1. Preserve the
    # copied values there except for the source's reflected zero writes below.
    ys = range(1 - ysize // 2, ysize // 2 + 1)
    xs = range(1 - xsize // 2, xsize // 2 + 1)
    for t, d in np.ndindex(tcount, directions):
        with _operation(direction=d):
            for m, cutoff in enumerate(filtering.cutoffs):
                slots: tuple[int, ...] = (0,) if m == 0 else (2 * m - 1, 2 * m)
                plus = np.zeros((zsize, ysize, xsize), np.complex128) if m else None
                for y in ys:
                    for x in xs:
                        if m == 0 and x < 0:
                            continue
                        reflected = x < 0
                        row, column = (-y % ysize, -x) if reflected else (y % ysize, x)
                        fx, fy = x * filtering.dx, y * filtering.dy
                        if hypot(fx, fy) <= filtering.radius:
                            for z in range(-cutoff, cutoff + 1):
                                scale = filtering.native_filter_scale(d, m, fx, fy, z)
                                axial = (-z if reflected else z) % zsize
                                # Read prepared coefficients, before any relocation.
                                even = original[t, d, slots[0], axial, row, column]
                                if reflected:
                                    even = even.conjugate()
                                if m == 0:
                                    filtered[t, d, 0, axial, row, column] = even * scale
                                else:
                                    odd = original[t, d, 2 * m, axial, row, column]
                                    if reflected:
                                        odd = odd.conjugate()
                                    assert plus is not None
                                    plus[z % zsize, y % ysize, x % xsize] = (
                                        even + 1j * odd
                                    ) * scale
                        else:
                            for z in range(-cutoff, cutoff + 1):
                                for slot in slots:
                                    filtered[t, d, slot, z % zsize, row, column] = 0
                        for slot in slots:
                            filtered[t, d, slot, cutoff + 1 : zsize - cutoff, row, column] = 0
                if plus is not None:
                    for y in ys:
                        for x in range(xsize // 2 + 1):
                            for z in range(-cutoff, cutoff + 1):
                                p = plus[z % zsize, y % ysize, x]
                                # The negative partner reflects every axis, not only x.
                                n = plus[-z % zsize, -y % ysize, -x % xsize].conjugate()
                                filtered[t, d, 2 * m - 1, z % zsize, y % ysize, x] = (p + n) / 2
                                filtered[t, d, 2 * m, z % zsize, y % ysize, x] = (p - n) / (2j)
                # Recombination copied every required partner out of this scratch.
                del plus
    _finite(filtered, "filtered quadrature result")


def signed_fourier_index(index: int, length: int) -> int:
    """Lift a wrapped Fourier index while keeping the even Nyquist positive.

    Parameters
    ----------
    index : int
        Native wrapped index from zero through length minus one.
    length : int
        Native full axis length before output enlargement.

    Returns
    -------
    int
        Signed Fourier-bin label; the positive Nyquist is never split.

    Notes
    -----
    See
    ``docs/contracts/c-equivalence-known-parameters-v1.md#zero-padding-inverse-scale-and-real-assembly``.
    """
    return index if index <= length // 2 else index - length


def assemble_signed_image(
    filtered: _C128,
    grid: _Grid,
    carriers: _F64,
    omit: bool,
    x_um: _F64,
    y_um: _F64,
    explode: float = 1.0,
) -> _F64:
    """Embed native harmonics, relocate carriers and accumulate signed real samples.

    Parameters
    ----------
    filtered : numpy.ndarray
        Filtered E/O half-storage, axes (time, direction, slot, z, y, half-x).
    grid : _Grid
        Native geometry and enlarged output dimensions.
    carriers : numpy.ndarray
        Fundamental (kx, ky), shape (direction, 2), cycles per micrometre.
    omit : bool
        Exclude the center harmonic from final accumulation.
    x_um, y_um : numpy.ndarray
        Centered lateral output coordinate labels in micrometres.
    explode : float, optional
        Signed phase multiplier; native filter coordinates remain unchanged.

    Returns
    -------
    numpy.ndarray
        Signed real image with axes (time, z, y, x).

    Notes
    -----
    ``docs/contracts/c-equivalence-known-parameters-v1.md#zero-padding-inverse-scale-and-real-assembly``
    specifies an unnormalized positive-exponential inverse sum u. With the CE06
    exploded-phase option the side contribution is
    2*Re(u*exp(+2*pi*i*explode*m*carrier.r)); the factor two supplies the signed partner.
    See
    ``docs/contracts/c-equivalence-acquisition-modes-v1.md#92-exact-zoom-embedding-inverse-dimensionality-and-exploded-phase``
    and ``docs/architecture/reconstruction-walkthrough.md#assemble-the-signed-image``.
    Centered coordinate labels do not shift the inverse array. Retain negative
    samples and the upstream preparation scale without a final average or gain.
    """
    tcount, directions, _, zsize, ysize, _ = filtered.shape
    xsize = grid.shape[-1]
    oz, oy, ox = grid.output_shape
    image = np.zeros((tcount, oz, oy, ox), np.float64)
    for t, d in np.ndindex(tcount, directions):
        with _operation(direction=d):
            for m in range(int(omit), grid.orders):
                padded = np.zeros(grid.output_shape, np.complex128)
                for k in range(zsize):
                    z = signed_fourier_index(k, zsize)
                    for i in range(ysize):
                        y = signed_fourier_index(i, ysize)
                        for j in range(xsize):
                            x = signed_fourier_index(j, xsize)
                            if x < 0:
                                zi, yi, xi = -z % zsize, -y % ysize, -x
                            else:
                                zi, yi, xi = z % zsize, y % ysize, x
                            even = filtered[t, d, 0 if m == 0 else 2 * m - 1, zi, yi, xi]
                            if x < 0:
                                even = even.conjugate()
                            value = even
                            if m:
                                odd = filtered[t, d, 2 * m, zi, yi, xi]
                                if x < 0:
                                    odd = odd.conjugate()
                                value += 1j * odd
                            padded[z % oz, y % oy, x % ox] = value
                _finite(padded, "embedded coefficients")
                # norm="forward" leaves the inverse unnormalized: no voxel-count
                # division is added to the upstream preparation scale.
                if zsize == 1:
                    # True 2D transforms only plane zero, even with axial enlargement.
                    spatial = np.zeros_like(padded)
                    spatial[0] = cast(_C128, ifftn(padded[0], norm="forward"))
                else:
                    spatial = cast(_C128, ifftn(padded, norm="forward"))
                # Embedding has no further use after the inverse transform.
                del padded
                _finite(spatial, "inverse transform result")
                if m == 0:
                    image[t] += spatial.real
                else:
                    # Relocate continuous carriers with the positive centered ramp;
                    # integer embedding above retains the positive native Nyquist.
                    phase = (
                        2
                        * np.pi
                        * explode
                        * m
                        * (carriers[d, 0] * x_um[None, :] + carriers[d, 1] * y_um[:, None])
                    )
                    _finite(phase, "assembly carrier phase")
                    image[t] += 2 * (spatial * np.exp(1j * phase)).real
                _finite(image[t], "assembled image result")
                del spatial
    return image


def _readonly(array: Any) -> Any:
    _finite(array, "result")
    array.setflags(write=False)
    return array


# Single-profile records import this module's shared numerical helpers. Resolve
# those types through the public package once initialization has completed.
@overload
def reconstruct_known(
    bands: PreparedBands | AcquisitionBands,
    transfer: OpticalTransfer,
    *,
    carriers_cyc_um: Any,
    modulation: Any,
    wavelength_nm: int,
    numerical_aperture: float,
    immersion_index: float,
    wiener: float,
    suppress_singularities: bool = True,
    suppression_radius_bins: float = 10.0,
    dampen_order0: bool = False,
    omit_order0: bool = False,
    omit_kz0: bool = False,
    output_taper: str = "cosine",
    wiener_increment: float = 0.0,
    power_taper_exponent: float | None = None,
    precise_taper: bool = False,
    filter_overlaps: bool = True,
    explode_factor: float = 1.0,
    precision: Literal["double"] = "double",
) -> KnownReconstruction: ...


@overload
def reconstruct_known(
    bands: "simrecon.PreparedBands32",
    transfer: OpticalTransfer,
    *,
    carriers_cyc_um: Any,
    modulation: Any,
    wavelength_nm: int,
    numerical_aperture: float,
    immersion_index: float,
    wiener: float,
    suppress_singularities: bool = True,
    suppression_radius_bins: float = 10.0,
    dampen_order0: bool = False,
    omit_order0: bool = False,
    omit_kz0: bool = False,
    output_taper: str = "cosine",
    wiener_increment: float = 0.0,
    power_taper_exponent: float | None = None,
    precise_taper: bool = False,
    filter_overlaps: bool = True,
    explode_factor: float = 1.0,
    precision: Literal["single-mixed-v1"],
) -> "simrecon.KnownReconstruction32": ...


@overload
def reconstruct_known(
    bands: "PreparedBands | AcquisitionBands | simrecon.PreparedBands32",
    transfer: OpticalTransfer,
    *,
    carriers_cyc_um: Any,
    modulation: Any,
    wavelength_nm: int,
    numerical_aperture: float,
    immersion_index: float,
    wiener: float,
    suppress_singularities: bool = True,
    suppression_radius_bins: float = 10.0,
    dampen_order0: bool = False,
    omit_order0: bool = False,
    omit_kz0: bool = False,
    output_taper: str = "cosine",
    wiener_increment: float = 0.0,
    power_taper_exponent: float | None = None,
    precise_taper: bool = False,
    filter_overlaps: bool = True,
    explode_factor: float = 1.0,
    precision: str,
) -> "KnownReconstruction | simrecon.KnownReconstruction32": ...


def reconstruct_known(
    bands: "PreparedBands | AcquisitionBands | simrecon.PreparedBands32",
    transfer: OpticalTransfer,
    *,
    carriers_cyc_um: Any,
    modulation: Any,
    wavelength_nm: int,
    numerical_aperture: float,
    immersion_index: float,
    wiener: float,
    suppress_singularities: bool = True,
    suppression_radius_bins: float = 10.0,
    dampen_order0: bool = False,
    omit_order0: bool = False,
    omit_kz0: bool = False,
    output_taper: str = "cosine",
    wiener_increment: float = 0.0,
    power_taper_exponent: float | None = None,
    precise_taper: bool = False,
    filter_overlaps: bool = True,
    explode_factor: float = 1.0,
    precision: str = "double",
) -> "KnownReconstruction | simrecon.KnownReconstruction32":
    """Filter native bands and assemble a signed image with supplied parameters.

    Parameters
    ----------
    bands : PreparedBands, AcquisitionBands or PreparedBands32
        At least two orders are required. Single requires canonical PreparedBands32;
        double also supports AcquisitionBands with native Z1.
    transfer : OpticalTransfer
        Complete accepted CE03 radial or full tables shared across directions.
    carriers_cyc_um : numpy.ndarray
        Fundamental (kx, ky), shape (direction, 2), cycles per micrometre.
    modulation : numpy.ndarray
        Complex positive-side modulation, shape (direction, orders-1).
    wavelength_nm : int
        Emission wavelength, 1 through 32767 nanometres.
    numerical_aperture, immersion_index : float
        Positive aperture <= min(2, immersion); immersion in [1, 2].
    wiener : float
        Explicit positive Wiener parameter; its square enters each denominator.
    suppress_singularities : bool, optional
        Apply source physical-radius suppression, including default order zero.
    suppression_radius_bins : float, optional
        Signed outer suppression radius in units of the smaller lateral step.
    dampen_order0, omit_order0, omit_kz0 : bool, optional
        Source order-zero branches. Dampening precedes omission in weights;
        final assembly omits order zero whenever omit_order0 is true.
    output_taper : {'cosine', 'none', 'power'}, optional
        Shifted object-frequency taper after native division. Power requires an exponent.
    wiener_increment : float, optional
        Full-series increment, applied as increment/T before each time.
    power_taper_exponent : float or None, optional
        Required exponent for power taper; exponent zero gives constant one.
    precise_taper : bool, optional
        Precompute source sectors and use their defined 2D intersections.
    filter_overlaps : bool, optional
        Include all overlaps, or only other center powers for center orders.
    explode_factor : float, optional
        Signed assembly-phase multiplier; filtering uses original carriers.
    precision : {'double', 'single-mixed-v1'}, optional
        Explicit arithmetic/storage profile. Omission preserves the double path.
        Single supports only the stationary 3D default-equivalent CE06 options.

    Returns
    -------
    KnownReconstruction or KnownReconstruction32
        Owned read-only image, quadratures, coordinates and exact settings.

    Raises
    ------
    ReconstructionError
        For invalid inputs, unsafe actual transfer stencils, representation or
        numerical failures. Allocation/backend failures retain their causes.
    """
    if type(precision) is not str or precision not in ("double", "single-mixed-v1"):
        raise ReconstructionError("precision must be exactly 'double' or 'single-mixed-v1'")
    from . import single_known

    if precision == "single-mixed-v1":
        if not issubclass(type(bands), single_known.PreparedBands32):
            raise ReconstructionError("single-mixed-v1 bands require a PreparedBands32 record")
        return single_known._reconstruct_single(
            cast("single_known.PreparedBands32", bands),
            transfer,
            carriers_cyc_um=carriers_cyc_um,
            modulation=modulation,
            wavelength_nm=wavelength_nm,
            numerical_aperture=numerical_aperture,
            immersion_index=immersion_index,
            wiener=wiener,
            suppress_singularities=suppress_singularities,
            suppression_radius_bins=suppression_radius_bins,
            dampen_order0=dampen_order0,
            omit_order0=omit_order0,
            omit_kz0=omit_kz0,
            output_taper=output_taper,
            wiener_increment=wiener_increment,
            power_taper_exponent=power_taper_exponent,
            precise_taper=precise_taper,
            filter_overlaps=filter_overlaps,
            explode_factor=explode_factor,
        )
    if issubclass(type(bands), single_known.PreparedBands32):
        raise ReconstructionError(
            "double precision bands require PreparedBands or AcquisitionBands"
        )
    with _capture_policy(False):
        return _reconstruct_known(
            cast("PreparedBands | AcquisitionBands", bands),
            transfer,
            carriers_cyc_um=carriers_cyc_um,
            modulation=modulation,
            wavelength_nm=wavelength_nm,
            numerical_aperture=numerical_aperture,
            immersion_index=immersion_index,
            wiener=wiener,
            suppress_singularities=suppress_singularities,
            suppression_radius_bins=suppression_radius_bins,
            dampen_order0=dampen_order0,
            omit_order0=omit_order0,
            omit_kz0=omit_kz0,
            output_taper=output_taper,
            wiener_increment=wiener_increment,
            power_taper_exponent=power_taper_exponent,
            precise_taper=precise_taper,
            filter_overlaps=filter_overlaps,
            explode_factor=explode_factor,
        )


def _reconstruct_known(
    bands: PreparedBands | AcquisitionBands | _CompactBands,
    transfer: OpticalTransfer,
    *,
    carriers_cyc_um: Any,
    modulation: Any,
    wavelength_nm: int,
    numerical_aperture: float,
    immersion_index: float,
    wiener: float,
    suppress_singularities: bool = True,
    suppression_radius_bins: float = 10.0,
    dampen_order0: bool = False,
    omit_order0: bool = False,
    omit_kz0: bool = False,
    output_taper: str = "cosine",
    wiener_increment: float = 0.0,
    power_taper_exponent: float | None = None,
    precise_taper: bool = False,
    filter_overlaps: bool = True,
    explode_factor: float = 1.0,
) -> KnownReconstruction:
    """Shared scientific core; the caller chooses only diagnostic capture."""
    with _operation():
        grid, quadratures, noise = _validate_bands(bands)
        acquisition = issubclass(type(bands), (AcquisitionBands, _CompactBands))
        table = validate_optical_transfer(transfer, require_actual=acquisition)
        if table.norders < grid.orders:
            raise ReconstructionError("transfer has insufficient orders")
        resolve_integer = _acquisition_integer if acquisition else _integer
        resolve_scalar = _acquisition_scalar if acquisition else _scalar
        wavelength = resolve_integer(wavelength_nm, "wavelength_nm")
        if wavelength > 32767:
            raise ReconstructionError("wavelength_nm exceeds signed-short representation")
        na = resolve_scalar(numerical_aperture, "numerical_aperture", positive=True)
        immersion = resolve_scalar(immersion_index, "immersion_index", positive=True)
        declared_na = _optics_value(numerical_aperture)
        declared_immersion = _optics_value(immersion_index)
        if not 1 <= declared_immersion <= 2:
            raise ReconstructionError("immersion_index must lie in [1,2]")
        if not 0 < declared_na <= declared_immersion:
            raise ReconstructionError("numerical_aperture exceeds caller physical domain")
        w = resolve_scalar(wiener, "wiener", positive=True)
        increment = _acquisition_scalar(wiener_increment, "wiener_increment")
        # Rounded preincrements can change the sign of a decreasing sequence's
        # endpoint. Evaluate that endpoint once without dividing by T.
        endpoint = _positive(w + increment, "effective Wiener parameter")
        explode = _acquisition_scalar(explode_factor, "explode_factor")
        exponent = (
            None
            if power_taper_exponent is None
            else _acquisition_scalar(power_taper_exponent, "power_taper_exponent")
        )
        sr_bins = resolve_scalar(suppression_radius_bins, "suppression_radius_bins")
        flags = {
            "suppress_singularities": suppress_singularities,
            "dampen_order0": dampen_order0,
            "omit_order0": omit_order0,
            "omit_kz0": omit_kz0,
            "precise_taper": precise_taper,
            "filter_overlaps": filter_overlaps,
        }
        for name, flag in flags.items():
            actual = acquisition or name in ("precise_taper", "filter_overlaps")
            valid = (
                issubclass(type(flag), (bool, np.bool_))
                if actual
                else isinstance(flag, (bool, np.bool_))
            )
            if not valid:
                raise ReconstructionError(f"{name} must be a boolean")
        if not issubclass(type(output_taper), str):
            raise ReconstructionError("output_taper must be cosine, none or power")
        taper_text = str.__str__(output_taper)
        extended = (
            acquisition
            or increment != 0
            or exponent is not None
            or precise_taper
            or not filter_overlaps
            or explode != 1
            or taper_text == "power"
        )
        if extended:
            output_taper = taper_text
        taper_choices = ("cosine", "none", "power") if extended else ("cosine", "none")
        if output_taper not in taper_choices:
            raise ReconstructionError("output_taper must be cosine, none or power")
        power = extended and output_taper == "power"
        if power and exponent is None:
            raise ReconstructionError("output_taper='power' requires power_taper_exponent")
        if grid.mode == "2d":
            k = table.samples.shape[-1] if table.layout == "radial" else table.samples.shape[1]
            if k != 1:
                raise ReconstructionError("true 2d bands require transfer axial K=1")
        directions = grid.shape[1]
        carriers = _parameter_array(
            carriers_cyc_um,
            "carriers_cyc_um",
            (directions, 2),
            complex_ok=False,
        )
        mods = _parameter_array(
            modulation,
            "modulation",
            (directions, grid.orders - 1),
            complex_ok=True,
        )
        dzf = _positive(
            1 / (grid.shape[3] * grid.dz) if grid.dz > 0 else table.dkz_cyc_um, "dz sampling"
        )
        radius, cuts = calculate_native_support(grid, carriers, wavelength, na, immersion, dzf)
        dx = _positive(1 / (grid.shape[-1] * grid.dxy), "dxy sampling")
        dy = _positive(1 / (grid.shape[-2] * grid.dxy), "dxy sampling")
        amplitudes = np.ones((directions, grid.orders), np.complex128)
        amplitudes[:, 1:] = mods
        inverse_noise = 1 / np.array(noise, dtype=np.float64, copy=True)
        _finite(inverse_noise, "inverse noise weight")
        taper_radius = _positive(radius + hypot(*carriers[0]) * (grid.orders - 1), "taper cutoff")
        sr = sr_bins * min(dx, dy)
        _finite(sr, "suppression radius")
        private_compact = _COMPACT_CAPTURE.get() and isinstance(bands, _CompactBands)
        # Only private compact preparation storage can serve as the stable source;
        # full/direct stages retain their independent snapshot of mutable bands.
        original = (
            quadratures
            if private_compact
            else np.array(quadratures, dtype=np.complex128, copy=True)
        )
        filtered = np.empty_like(original)
        mode_trace: list[ModeEvent] = []
        effective = []
        step = increment / grid.shape[0]
        current = w
        for t in range(grid.shape[0]):
            previous = current
            if increment < 0 and t == grid.shape[0] - 1:
                current = endpoint
            else:
                current = _positive(current + step, "effective Wiener parameter")
            square = _positive(current * current, "wiener square")
            effective.append(current)
            if extended:
                event(
                    mode_trace,
                    "wiener-step",
                    t,
                    0,
                    previous=previous,
                    increment=step,
                    effective=current,
                )
            precise = (
                _PreciseTaper(carriers, grid.orders, radius, mode_trace, t)
                if precise_taper
                else None
            )
            filtering = _Filter(
                table,
                carriers,
                amplitudes,
                inverse_noise[t] if acquisition else inverse_noise,
                dx,
                dy,
                dzf,
                radius,
                cuts,
                taper_radius,
                sr,
                square,
                bool(suppress_singularities),
                bool(dampen_order0),
                bool(omit_order0),
                bool(omit_kz0),
                output_taper == "cosine",
                exponent if power else None,
                precise,
                bool(filter_overlaps),
            )
            if private_compact:
                # Preserve copied odd-Y/Y1 coefficients and reflected partial writes.
                destination = filtered[t : t + 1]
                destination[...] = original[t : t + 1]
                _filter_native_quadratures_into(original[t : t + 1], grid, filtering, destination)
            else:
                filtered[t : t + 1] = filter_native_quadratures(
                    original[t : t + 1], grid, filtering
                )
        # Filtering has finished reading its stable source.
        del original
        oz, oy, ox = grid.output_shape
        x_um = (np.arange(ox, dtype=np.float64) - ox // 2) * (grid.dxy / grid.lateral)
        y_um = (np.arange(oy, dtype=np.float64) - oy // 2) * (grid.dxy / grid.lateral)
        z_um = (np.arange(oz, dtype=np.float64) - oz // 2) * (grid.dz / grid.axial)
        for vector in (x_um, y_um, z_um):
            _finite(vector, "physical coordinates")
        image = assemble_signed_image(
            filtered, grid, carriers, bool(omit_order0), x_um, y_um, explode
        )
        resolved = (
            ("wavelength_nm", wavelength),
            ("numerical_aperture", na),
            ("immersion_index", immersion),
            ("wiener", w),
            ("suppress_singularities", bool(suppress_singularities)),
            ("suppression_radius_bins", sr_bins),
            ("dampen_order0", bool(dampen_order0)),
            ("omit_order0", bool(omit_order0)),
            ("omit_kz0", bool(omit_kz0)),
            ("output_taper", output_taper),
            ("dxy_um", grid.dxy),
            ("dz_um", grid.dz),
            ("lateral_zoom", grid.lateral),
            ("axial_zoom", grid.axial),
            ("input_scale", grid.scale),
        )
        if extended:
            resolved += (
                ("acquisition_mode", grid.mode),
                ("wiener_increment", increment),
                ("effective_wiener", tuple(effective)),
                ("power_taper_exponent", exponent),
                ("precise_taper", bool(precise_taper)),
                ("filter_overlaps", bool(filter_overlaps)),
                ("explode_factor", explode),
            )
        return KnownReconstruction(
            _readonly(image),
            _readonly(filtered),
            _readonly(x_um),
            _readonly(y_um),
            _readonly(z_um),
            _readonly(carriers),
            _readonly(mods),
            radius,
            _readonly(np.array(cuts, dtype=np.int64)),
            resolved,
            tuple(mode_trace),
        )
