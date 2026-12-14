"""FIJI140 public signed reconstruction-copy contract."""

from __future__ import annotations

import hashlib
import importlib
import math
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import tifffile

import simrecon
from fiji_reconstruction_fixture import MAX32, PRIVATE, reconstruction, sampling
from imagej_export_fixture import (
    NS,
    CompiledObserver,
    assert_values,
    compile_observer,
    decode_raw,
    json_with_exact_numbers,
    observe,
    scale_close,
)
from reconstruction_summary_fixture import analytical_case, scenario, walk_arrays


@pytest.fixture
def fiji() -> Any:
    return importlib.import_module("simrecon.fiji")


@pytest.fixture(scope="session")
def reader(tmp_path_factory: pytest.TempPathFactory) -> CompiledObserver:
    return compile_observer(tmp_path_factory.mktemp("reconstruction-reader"))


def snapshot(result: Any) -> list[tuple[Any, ...]]:
    return [
        (a.shape, a.dtype, a.strides, a.flags.writeable, a.tobytes()) for a in walk_arrays(result)
    ]


def assert_report(
    report: Any, path: Path, result: Any, pitch: tuple[float, float, float | None], stored: bytes
) -> None:
    image = result.image
    t, z, y, x = image.shape
    digest = hashlib.sha256(struct.pack(f"<{image.size}d", *image.flat)).hexdigest()
    rounded = struct.unpack(f"<{image.size}f", stored)
    errors = [abs(float(a) - b) for a, b in zip(image.flat, rounded, strict=True)]
    changed, maximum = sum(e != 0 for e in errors), max(errors)
    assert isinstance(report.destination, Path) and report.destination == path
    assert isinstance(report.shape_tzyx, tuple) and report.shape_tzyx == image.shape
    assert isinstance(report.pitch_um_xyz, tuple) and report.pitch_um_xyz == pitch
    assert type(report.planes_written) is int and report.planes_written == t * z
    assert type(report.changed_samples) is int and report.changed_samples == changed
    assert type(report.max_abs_error) is float and report.max_abs_error == maximum
    assert isinstance(report.source_sha256, str) and report.source_sha256.lower() == digest
    assert isinstance(report.metadata_json, str)
    metadata = json_with_exact_numbers(report.metadata_json)
    settings = dict(result.resolved_settings)
    acquisition = dict(settings["acquisition"])
    expected = dict(
        source_kind=type(result).__name__,
        source_revision=result.source_revision,
        source_sha256=report.source_sha256,
        source_dtype="float64",
        stored_dtype="float32",
        shape_tzyx=image.shape,
        pitch_um_xyz=pitch,
        origin_index_xyz=(x // 2, y // 2, z // 2),
        selected_channel=dict(result.source_declarations)["selected_channel"],
        intensity_unit=result.intensity_unit,
        intensity_semantics=result.intensity_semantics,
        acquisition_mode=acquisition["acquisition_mode"],
        storage_order=acquisition["storage_order"],
        plane_policy=settings["plane_policy"],
        original_shape=settings["original_shape"],
        effective_shape=settings["effective_shape"],
        changed_samples=changed,
        max_abs_error=maximum,
    )
    assert_values({key: metadata[key] for key in expected}, expected)
    assert isinstance(metadata["limitations"], list)
    assert all(item in metadata["limitations"] for item in result.limitations)
    with pytest.raises((AttributeError, TypeError)):
        report.planes_written = 0


def assert_file(
    path: Path,
    description: str,
    shape: tuple[int, ...],
    pitch: tuple[float, float, float | None],
    stored: bytes,
) -> None:
    t, z, y, x = shape
    with path.open("rb") as stream:
        assert stream.read(8) == struct.pack("<2sHHH", b"II", 43, 8, 0)
    with tifffile.TiffFile(path) as tif:
        assert len(tif.pages) == t * z
        first = tif.pages[0]
        assert isinstance(first, tifffile.TiffPage)
        assert PRIVATE not in first.description
        root = ET.fromstring(first.description)
        for n, page in enumerate(tif.pages):
            assert isinstance(page, tifffile.TiffPage)
            assert page.shape == (y, x) and not page.subifds
            assert page.compression == 1 and page.samplesperpixel == 1
            assert page.bitspersample == 32 and page.sampleformat == 3
            assert page.asarray().tobytes() == stored[n * y * x * 4 : (n + 1) * y * x * 4]
    q = "{" + NS + "}"
    assert root.tag == q + "OME"
    (image,) = root.findall(q + "Image")
    assert image.findtext(q + "Description") == description
    (pixels,) = image.findall(q + "Pixels")
    assert pixels.get("Type") == "float" and pixels.get("DimensionOrder") == "XYCZT"
    assert pixels.get("BigEndian", "false") in ("false", "0")
    assert [int(pixels.attrib["Size" + a]) for a in "XYCZT"] == [x, y, 1, z, t]
    channels = pixels.findall(q + "Channel")
    assert len(channels) <= 1
    for channel in channels:
        assert int(channel.get("SamplesPerPixel", "1")) == 1
    for axis, step in zip("XYZ", pitch, strict=True):
        key = "PhysicalSize" + axis
        if step is None:
            assert key not in pixels.attrib
        else:
            assert float(pixels.attrib[key]) == step
            assert pixels.get(key + "Unit", "µm") == "µm"
    assert image.find(q + "StageLabel") is None
    for element in root.iter():
        assert element.attrib.keys().isdisjoint(
            (
                "TimeIncrement",
                "DeltaT",
                "ExposureTime",
                "PositionX",
                "PositionY",
                "PositionZ",
                "ExcitationWavelength",
                "EmissionWavelength",
                "Gain",
            )
        )
    # The schema permits one range, one mapping per plane, or partitions.
    mapped = []
    for mapping in pixels.findall(q + "TiffData"):
        ifd = int(mapping.get("IFD", "0"))
        first_t, first_z, first_c = (int(mapping.get("First" + a, "0")) for a in "TZC")
        assert 0 <= first_z < z and 0 <= first_t < t and first_c == 0
        default_count = 1 if "IFD" in mapping.attrib else t * z
        count = int(mapping.get("PlaneCount", str(default_count)))
        assert 0 <= count <= t * z
        mapped.extend((ifd + k, first_t * z + first_z + k) for k in range(count))
    assert sorted(mapped) == [(n, n) for n in range(t * z)]


def assert_import(
    record: dict[str, Any],
    path: Path,
    shape: tuple[int, ...],
    pitch: tuple[float, float, float | None],
    stored: bytes,
) -> None:
    t, z, y, x = shape
    assert record["carrier_schema_valid"] is True
    assert record["used_files"] == [path.name]
    (raw,) = record["raw_series"]
    (view,) = record["imageplus"]
    assert raw["dimensions_xyczt"] == view["dimensions_xyczt"] == [x, y, 1, z, t]
    assert raw["order"] == "XYCZT" and raw["little_endian"] is True
    assert raw["pixel_type"] == "float" and raw["rgb"] is False
    assert len(raw["channels"]) <= 1
    assert all(channel["samples_per_pixel"] == 1 for channel in raw["channels"])
    assert raw["image_count"] == view["stack_size"] == t * z
    assert view["bit_depth"] == 32
    cal = view["calibration"]
    assert cal["frame_interval"] == 0 and cal["density_calibrated"] is False
    assert cal["unit"] in ("µm", "um", "micron", "micrometer", "micrometre")
    for axis, step in zip("xyz", pitch, strict=True):
        if step is None:
            assert raw["physical_um"][axis] is None and cal[axis] == 1
        else:
            scale_close(raw["physical_um"][axis], step)
            scale_close(cal[axis], step)
    for n in range(t * z):
        r, v = raw["planes"][n], view["planes"][n]
        assert r["n"] == n and v["stack_index"] == n + 1
        assert r["zct"] == v["zct"] == [n % z, 0, n // z]
        plane = stored[n * y * x * 4 : (n + 1) * y * x * 4]
        assert decode_raw(r) == plane
        assert v["primitive"] == "float[]"
        assert v["words"] == list(struct.unpack(f"<{y * x}I", plane))


@pytest.mark.parametrize(
    "name,shape,xy,dz",
    [
        ("full", (2, 8, 18, 24), 0.71 / 1.5, 1.13 / 2),
        ("literal", (2, 1, 24, 32), 1 / 2, 0.337),
        ("fractional", (2, 3, 18, 24), 1 / 1.5, None),
        ("strided", (1, 2, 2, 4), 1.0, 1.0),
    ],
)
def test_signed_copy_in_both_readers(
    tmp_path: Path,
    fiji: Any,
    reader: CompiledObserver,
    name: str,
    shape: tuple[int, ...],
    xy: float,
    dz: float | None,
) -> None:
    for public_name in ("export_reconstruction_imagej", "ReconstructionImagejReport"):
        assert not hasattr(simrecon, public_name)
    result = reconstruction(name)
    assert result.image.shape == shape
    before = snapshot(result)
    # C-order iteration of logical samples, independent scalar IEEE conversion.
    stored = struct.pack(f"<{result.image.size}f", *result.image.flat)
    if name == "full":
        # A repeated plane could hide a Z or T permutation in all three readers.
        t, z, y, x = shape
        size = y * x * 4
        assert len({stored[i : i + size] for i in range(0, len(stored), size)}) == t * z
    pitch = (xy, xy, dz)
    path = tmp_path / "signed.ome.tif"
    report = fiji.export_reconstruction_imagej(str(path) if name == "literal" else path, result)
    assert snapshot(result) == before
    assert isinstance(report, fiji.ReconstructionImagejReport)
    assert_report(report, path, result, pitch, stored)
    assert_file(path, report.metadata_json, shape, pitch, stored)
    assert_import(observe(path, tmp_path, reader), path, shape, pitch, stored)


@pytest.fixture
def small() -> Any:
    return simrecon.reconstruct_summary(**analytical_case())


def reject(fiji: Any, folder: Path, invalid: Any) -> None:
    with pytest.raises(ValueError):
        fiji.export_reconstruction_imagej(folder / "rejected.ome.tif", invalid)
    assert not list(folder.iterdir())


def test_reject_non_result(fiji: Any, tmp_path: Path, small: Any) -> None:
    reject(fiji, tmp_path, small.image)


@pytest.mark.parametrize("kind", ["rank", "float32", "empty", "x", "length", "y", "z", "nan-axis"])
def test_reject_bad_image_or_axes(fiji: Any, tmp_path: Path, small: Any, kind: str) -> None:
    if kind == "rank":
        bad = replace(small, image=small.image[0])
    elif kind == "float32":
        bad = replace(small, image=small.image.astype(np.float32))
    elif kind == "empty":
        bad = replace(small, image=small.image[:0])
    elif kind == "x":
        bad = replace(small, x_um=small.x_um + 1)
    elif kind == "length":
        bad = replace(small, y_um=small.y_um[:-1])
    elif kind == "y":
        bad = replace(small, y_um=small.y_um[::-1])
    elif kind == "z":
        bad = replace(small, z_um=small.z_um * 2)
    else:
        x = small.x_um.copy()
        x[-1] = math.nan
        bad = replace(small, x_um=x)
    reject(fiji, tmp_path, bad)


def test_no_z_sampling_requires_zero_labels(fiji: Any, tmp_path: Path) -> None:
    true2d = reconstruction("fractional")
    reject(fiji, tmp_path, replace(true2d, z_um=np.array([-1.0, 0.0, 1.0])))


@pytest.mark.parametrize(
    "value",
    [
        math.nan,
        math.inf,
        -math.inf,
        math.nextafter(MAX32, math.inf),
        math.nextafter(-MAX32, -math.inf),
        2**-150,
        -(2**-151),
    ],
)
def test_invalid_final_sample_prevents_creation(
    fiji: Any, tmp_path: Path, small: Any, value: float
) -> None:
    image = small.image.copy()
    image.flat[-1] = value
    result = replace(small, image=image)
    before = snapshot(result)
    reject(fiji, tmp_path, result)
    assert snapshot(result) == before


@pytest.mark.parametrize(
    "changes",
    [
        dict(dxy_um=0.0),
        dict(dxy_um=2**-150),
        dict(dxy_um=2.0**128),
        dict(dz_um=0.0),
        dict(dz_um=-1.0),
        dict(dz_um=2**-150),
        dict(dz_um=2.0**128),
    ],
)
def test_invalid_spacing(fiji: Any, tmp_path: Path, small: Any, changes: dict[str, float]) -> None:
    reject(fiji, tmp_path, sampling(small, **changes))


def test_true2d_positive_pitch_uses_axial_zoom(fiji: Any, tmp_path: Path) -> None:
    case = scenario("fractional")
    case["acquisition"]["dz_um"] = 0.337
    result = simrecon.reconstruct_summary(**case)
    # The raw pitch itself is representable, its post-zoom value rounds to zero.
    reject(fiji, tmp_path, sampling(result, dz_um=2**-149))
    path = tmp_path / "positive-z.ome.tif"
    pitch = (1 / 1.5, 1 / 1.5, 0.337 / 3)
    report = fiji.export_reconstruction_imagej(path, result)
    stored = struct.pack(f"<{result.image.size}f", *result.image.flat)
    assert_report(report, path, result, pitch, stored)
    assert_file(path, report.metadata_json, result.image.shape, pitch, stored)


@pytest.mark.parametrize(
    "xy,dz",
    [
        (2**-149, MAX32),
        # Spacings need only round to positive finite binary32. Preserve the
        # original binary64 even just outside the exact binary32 endpoints.
        (3 * 2**-151, math.nextafter(MAX32, math.inf)),
    ],
)
def test_spacing_limits_and_exact_image(
    fiji: Any, tmp_path: Path, small: Any, xy: float, dz: float
) -> None:
    result = sampling(small, dxy_um=xy, dz_um=dz)
    result = replace(result, image=np.zeros_like(result.image))
    path = tmp_path / "limits.ome.tif"
    report = fiji.export_reconstruction_imagej(path, result)
    pitch = (xy, xy, dz)
    stored = bytes(result.image.size * 4)
    assert_report(report, path, result, pitch, stored)
    assert_file(path, report.metadata_json, result.image.shape, pitch, stored)


@pytest.mark.parametrize("kind", ["regular", "symlink", "dangling"])
def test_exclusive_creation(fiji: Any, tmp_path: Path, small: Any, kind: str) -> None:
    path = tmp_path / "claimed.ome.tif"
    target = path if kind == "regular" else tmp_path / "original"
    sentinel = b"user data\x00\xff"
    if kind != "dangling":
        target.write_bytes(sentinel)
    if target != path:
        path.symlink_to(target)
    original = path.lstat()
    with pytest.raises(FileExistsError):
        fiji.export_reconstruction_imagej(path, small)
    assert (
        path.lstat().st_ino == original.st_ino and path.lstat().st_mtime_ns == original.st_mtime_ns
    )
    if target != path:
        assert path.readlink() == target
    if kind == "dangling":
        assert not target.exists()
    else:
        assert target.read_bytes() == sentinel


def test_parent_is_a_regular_file(fiji: Any, tmp_path: Path, small: Any) -> None:
    parent = tmp_path / "occupied"
    parent.write_bytes(b"original")
    with pytest.raises(OSError):
        fiji.export_reconstruction_imagej(parent / "result.ome.tif", small)
    assert parent.read_bytes() == b"original"


def test_operation_time_failure(tmp_path: Path) -> None:
    child = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("fiji_reconstruction_fixture.py")),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert child.returncode == 0, child.stdout + child.stderr
    assert "Observed constrained write failure" in child.stdout
