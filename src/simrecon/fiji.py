"""Export a signed workflow result for Fiji's Bio-Formats importer."""

import hashlib
import json
import math
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import tifffile
from numpy.typing import NDArray

from .io.imagej_metadata import INT32_MAX, OME_NS
from .workflow.result import WorkflowReconstruction
from .workflow.summary import ReconstructionSummary

__all__ = ["ReconstructionImagejReport", "export_reconstruction_imagej"]

_Result = ReconstructionSummary | WorkflowReconstruction
_Pitch = tuple[float, float, float | None]
_FLOAT32_MAX = float(np.finfo(np.float32).max)
_COORDINATE_BLOCK = 65_536


@dataclass(frozen=True)
class ReconstructionImagejReport:
    """Completed export, original image digest and float32 rounding statistics."""

    destination: Path
    shape_tzyx: tuple[int, int, int, int]
    planes_written: int
    pitch_um_xyz: _Pitch
    changed_samples: int
    max_abs_error: float
    source_sha256: str
    metadata_json: str


def _spacing(pitch: float, zoom: float) -> float:
    if not math.isfinite(zoom) or zoom <= 0:
        raise ValueError("Zoom must be finite and positive")
    step = float(pitch) / float(zoom)
    with np.errstate(over="ignore", under="ignore"):
        rounded = np.float32(step)
    if not math.isfinite(rounded) or rounded <= 0:
        raise ValueError("Output spacing must round to a positive finite float32 in µm")
    return step


def _sampling(result: _Result, acquisition: dict[str, Any]) -> _Pitch:
    xy = _spacing(acquisition["dxy_um"], acquisition["lateral_zoom"])
    dz = acquisition["dz_um"]
    undeclared = acquisition["acquisition_mode"] == "2d" and dz == 0
    z = None if undeclared else _spacing(dz, acquisition["axial_zoom"])
    pitch = (xy, xy, z)
    _, nz, ny, nx = result.image.shape
    axes = (result.x_um, result.y_um, result.z_um)
    for axis, size, step in zip(axes, (nx, ny, nz), pitch, strict=True):
        if np.shape(axis) != (size,):
            raise ValueError("Coordinate length must match the corresponding image dimension")
        # In a deep stack the Z vector can be larger than an XY plane.
        for start in range(0, size, _COORDINATE_BLOCK):
            stop = min(start + _COORDINATE_BLOCK, size)
            indices = np.arange(start, stop, dtype=np.float64)
            expected = (indices - size // 2) * (step or 0.0)
            if not np.array_equal(axis[start:stop], expected):
                raise ValueError("Coordinates must match the centered output grid")
    return pitch


def _planes(image: NDArray[np.float64]) -> Iterator[NDArray[np.float64]]:
    # Reshaping a strided image could copy the entire volume.
    for frame in image:
        yield from frame


def _measure(image: NDArray[np.float64]) -> tuple[int, float, str]:
    digest = hashlib.sha256()
    changed = 0
    maximum = 0.0
    for plane in _planes(image):
        if not np.isfinite(plane).all() or np.abs(plane).max() > _FLOAT32_MAX:
            raise ValueError("Image samples must be finite and within the float32 range")
        digest.update(np.ascontiguousarray(plane, dtype="<f8"))
        with np.errstate(under="ignore"):
            stored = plane.astype("<f4")
        if np.any((stored == 0) & (plane != 0)):
            raise ValueError("A nonzero image sample would round to zero in float32")
        changed += int(np.count_nonzero(plane != stored))
        error = plane - stored
        np.abs(error, out=error)
        maximum = max(maximum, float(error.max()))
        del error, stored
    return changed, maximum, digest.hexdigest()


def _prepare(destination: Path, result: _Result) -> ReconstructionImagejReport:
    if not isinstance(result, (ReconstructionSummary, WorkflowReconstruction)):
        raise ValueError("Expected a reconstruction summary or full workflow result")
    image = result.image
    if type(image) is not np.ndarray or image.ndim != 4 or image.dtype != np.float64:
        raise ValueError("Expected a native float64 image in T,Z,Y,X order")
    t, z, y, x = image.shape
    if min(image.shape) <= 0 or t * z > INT32_MAX or 4 * y * x > INT32_MAX:
        raise ValueError("Plane count and XY plane bytes must fit positive signed 32-bit integers")

    settings = dict(result.resolved_settings)
    acquisition = dict(settings["acquisition"])
    pitch = _sampling(result, acquisition)
    changed, maximum, digest = _measure(image)
    metadata = json.dumps(
        {
            "shape_tzyx": image.shape,
            "pitch_um_xyz": pitch,
            "origin_index_xyz": (x // 2, y // 2, z // 2),
            "source_kind": type(result).__name__,
            "source_revision": result.source_revision,
            "source_dtype": "float64",
            "stored_dtype": "float32",
            "source_sha256": digest,
            "changed_samples": changed,
            "max_abs_error": maximum,
            "selected_channel": dict(result.source_declarations)["selected_channel"],
            "intensity_unit": result.intensity_unit,
            "intensity_semantics": result.intensity_semantics,
            "acquisition_mode": acquisition["acquisition_mode"],
            "storage_order": acquisition["storage_order"],
            "plane_policy": settings["plane_policy"],
            "original_shape": settings["original_shape"],
            "effective_shape": settings["effective_shape"],
            "limitations": result.limitations,
        },
        ensure_ascii=True,
        allow_nan=False,
    )
    return ReconstructionImagejReport(
        destination, (t, z, y, x), t * z, pitch, changed, maximum, digest, metadata
    )


def _ome_xml(report: ReconstructionImagejReport) -> bytes:
    t, z, y, x = report.shape_tzyx
    root = ET.Element("OME", xmlns=OME_NS)
    image = ET.SubElement(root, "Image", ID="Image:0", Name="Reconstruction")
    ET.SubElement(image, "Description").text = report.metadata_json
    pixels = ET.SubElement(
        image,
        "Pixels",
        ID="Pixels:0",
        DimensionOrder="XYCZT",
        Type="float",
        BigEndian="false",
        SizeX=str(x),
        SizeY=str(y),
        SizeC="1",
        SizeZ=str(z),
        SizeT=str(t),
    )
    for axis, step in zip("XYZ", report.pitch_um_xyz, strict=True):
        if step is not None:
            pixels.set("PhysicalSize" + axis, repr(step))
            pixels.set("PhysicalSize" + axis + "Unit", "µm")
    ET.SubElement(pixels, "Channel", ID="Channel:0:0", SamplesPerPixel="1")
    ET.SubElement(pixels, "TiffData", IFD="0", PlaneCount=str(report.planes_written))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def export_reconstruction_imagej(
    destination: str | Path, result: _Result
) -> ReconstructionImagejReport:
    """Write one signed, spatially calibrated float32 OME-BigTIFF series.

    Parameters
    ----------
    destination : str or Path
        New file path. Existing files and links are never replaced.
    result : ReconstructionSummary or WorkflowReconstruction
        Unmodified workflow result. Keep the image and coordinates stable
        through validation and writing.

    Returns
    -------
    ReconstructionImagejReport
        Shape, sampling, float64 source digest, conversion errors and the
        JSON embedded in the OME image description.

    Raises
    ------
    ValueError
        The image, coordinates or sampling cannot be represented as required.
    OSError
        Creation or writing failed. A partial new file may remain.

    Notes
    -----
    Two passes keep pixel scratch bounded by one XY plane at a time.
    Z varies fastest within each frame. Undeclared 2D depth has no physical
    scale. No time interval, intensity scaling or clipping is applied.
    """
    report = _prepare(Path(destination), result)
    description = _ome_xml(report)
    with (
        report.destination.open("xb") as handle,
        tifffile.TiffWriter(handle, bigtiff=True, byteorder="<", ome=False) as writer,
    ):
        for index, plane in enumerate(_planes(result.image)):
            with np.errstate(under="ignore"):
                data = plane.astype("<f4").tobytes()
            # A bytes iterator uses ordinary file writes, preserving OS errors
            # that NumPy's tofile can obscure.
            writer.write(
                iter((data,)),
                shape=plane.shape,
                dtype="<f4",
                photometric="minisblack",
                metadata=None,
                description=description if index == 0 else None,
                rowsperstrip=plane.shape[0],
                software="simrecon",
            )
            del data
    return report
