# Open a signed reconstruction in Fiji

Use `simrecon.fiji.export_reconstruction_imagej` to save a spatially calibrated
viewing copy. It accepts a [summary](reconstruction-summary.md) or a
[full workflow result](c-workflow.md). The Python writer runs without Java or
Fiji. For raw illumination settings, see [acquisition export](imagej-export.md).

## Write the installed example

Run this in the [demo environment](installed-demo.md) in a writable directory.
Choose a new filename for each export.

```python
from simrecon import reconstruct_summary
from simrecon.demo import load_example
from simrecon.fiji import export_reconstruction_imagej

specimen, settings, truth, average = load_example()
result = reconstruct_summary(specimen, **settings)
report = export_reconstruction_imagej("demo.ome.tif", result)
print(report.shape_tzyx, report.planes_written)  # (1, 4, 16, 16) 4
print(report.pitch_um_xyz)  # (0.5, 0.5, 1.0) µm
print(report.changed_samples, report.max_abs_error)
print(report.source_sha256)
```

The demo has 1,024 signed samples in calibrated differential detector counts.
Expect a maximum rounding error of about 1.17 × 10⁻⁷ counts. A negative value
means the simulated specimen is dimmer than the reference at that point.

## Open and measure

1. In Fiji use **Plugins > Bio-Formats > Bio-Formats Importer** to open
   `demo.ome.tif` from the local machine. Choose **Open all series**,
   **Grayscale**, **Hyperstack** and **XYCZT**. Keep files ungrouped.
   Turn off concatenation, channel/Z/time splitting, cropping, ranges,
   dimension swapping, tile stitching, virtual stacks, autoscaling and
   metadata, OME-XML and region-of-interest displays.
   See the [importer guide](imagej-export.md#fiji-importer-options) if Fiji
   skips the options dialog.
2. In **Image > Properties** check one channel, four slices, one frame,
   pixel width and height 0.5 µm and voxel depth 1 µm. Choose **slice 3**
   (Python Z index 2). If the display looks dark, adjust **Image > Adjust >
   Brightness/Contrast** for viewing. Keep the image in 32-bit floating point.
3. With the image active, run this ImageJ macro in **Plugins > New > Macro**.
   It prints the top-left sample, then a horizontal profile with distances
   from the start of the line. Pixel indices are zero-based.

```ijm
Stack.setPosition(1, 3, 1);
print(d2s(getPixel(0, 0), 7));
makeLine(4, 8, 12, 8);
Roi.setStrokeWidth(1);
values = getProfile();
getPixelSize(unit, dx, dy);
for (i = 0; i < values.length; i++)
    print(i * dx, unit, d2s(values[i], 6));
```

Expect **−1.8739433** at (0, 0). Use **Analyze > Measure** on the line to
check its length, (12 − 4) × 0.5 = **4 µm**. **Analyze > Plot Profile**
shows nine samples including both endpoints. Compare them with Python.

```python
import numpy as np

print(np.float32(result.image[0, 2, 0, 0]))
line = result.image[0, 2, 8, 4:13].astype(np.float32)
distances = result.x_um[4:13] - result.x_um[4]
for distance, value in zip(distances, line, strict=True):
    print(f"{distance:g} µm {value:.6f}")
```

| Distance along the line (µm) | 0 | 1 | 2 | 3 | 4 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Signed counts | −0.113375 | 0.105775 | 3.107718 | 0.027198 | −0.636573 |

The [reader tests](../../tests/test_fiji_reconstruction.py) use Bio-Formats
8.5.0 and ImageJ 1.54p with Java 21.0.7. They check the Open Microscopy
Environment (OME) XML, plane order, calibration and float words in both the
OME-TIFF reader and imported ImagePlus objects. The example measurements
were checked headlessly. Graphical dialogs and display contrast can vary.

## Interpret the axes

The copy contains one uncompressed little-endian OME-BigTIFF series with
one scalar channel. The workflow already selected the channel. The original
zero-based channel index, or `null` for an absent channel axis, remains in
the metadata. Each TIFF directory holds one XY plane. Z runs fastest within
each frame, so directory number `t * Z + z` holds `result.image[t, z]`.

X and Y spacing is `dxy_um / lateral_zoom`. Declared Z spacing is
`dz_um / axial_zoom`, including for a single slice. Python labels sample
`i` on a spatial axis of length `N` at `(i - N // 2) * spacing`. The demo
origin is (8, 8, 2) in zero-based X, Y, Z indices. The viewer may use a
different coordinate origin. Pixels stay in place, and distances agree.

- For true 2D reconstruction with axial zoom, the workflow's additional
  zero-filled planes remain in the stack. They supply no new depth information.
- For `literal-2d-stack`, T indexes the workflow's regrouped 2D frames.
  Treat those indices as ordinals. No export supplies measured time intervals.
- With 2D `dz_um=0`, the Python Z labels are all zero, the report gives
  `None` for Z pitch and the file omits physical Z spacing. A viewer default
  depth of 1 gives no physical distance.

## Precision and identity

The [writer](../../src/simrecon/fiji.py) leaves the float64 result untouched.
It rounds to float32 using nearest-even conversion in the standard environment,
preserving signed zeros and representable subnormals. It applies no clipping,
normalization or intensity calibration. The frozen `ReconstructionImagejReport`
counts numerically changed samples and gives the largest absolute difference
from the original in float64 arithmetic.

The OME Image description contains the exact `report.metadata_json` text.
It records the source type and revision, acquisition mode, plane policy,
storage order, original and effective shapes, output shape and sampling,
center indices, channel, intensity meaning and units, limitations and
conversion statistics. `source_sha256` hashes the original image's
little-endian float64 bytes in C order. It identifies pixel content alone.
Keep the experimental inputs and settings for reproducibility.

To retain the exact image and coordinates separately, use a new file.

```python
import hashlib
from pathlib import Path
import numpy as np

path = Path("demo-float64.npz")
with path.open("xb") as stream:
    np.savez(stream, image=result.image, x_um=result.x_um, y_um=result.y_um, z_um=result.z_um)

with np.load(path, allow_pickle=False) as saved:
    image = saved["image"]
    assert image.shape == report.shape_tzyx and image.dtype == np.float64
    digest = hashlib.sha256()
    for frame in image:
        for plane in frame:
            digest.update(np.ascontiguousarray(plane, dtype="<f8"))
    assert digest.hexdigest() == report.source_sha256
    for name in ("x_um", "y_um", "z_um"):
        np.testing.assert_array_equal(saved[name], getattr(result, name))
```

## Limits and failures

Supply a plain native float64 NumPy image in (T, Z, Y, X) order with matching
coordinate vectors. Noncontiguous storage is supported. Each dimension,
`T * Z` and `4 * X * Y` bytes must fit a positive signed 32-bit integer.
Declared output spacings must round to finite positive float32 values.
Nonfinite pixels, magnitudes above the float32 maximum and nonzero values
that would round to zero cause `ValueError` before file creation.

The writer scans the image before writing and processes one XY plane at a
time in both passes. Keep the result unchanged throughout. BigTIFF uses
64-bit offsets. Large files still need sufficient disk space and viewer
memory. Existing files and links raise `FileExistsError`. A write or close
failure raises `OSError` and can leave a partial new file. Discard it and
retry with a fresh path. Publication is neither atomic nor crash durable.
