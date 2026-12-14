# Check a reconstruction against a known specimen

The demo uses a small periodic specimen whose signed density contrast is known
analytically. It reconstructs simulated detector counts with the
[public workflow](c-workflow.md). Only the comparison uses the truth and the
conventional image. You can run it offline without a checkout, test tools,
Java, a display or an output directory.

## Run the installed example

Follow the [quick start](../../README.md#install-and-run-the-quick-start) for
a locked install from source. Alternatively, in a fresh directory with the
wheel built from this revision, use [uv](https://docs.astral.sh/uv/).

```sh
uv venv --python 3.13
uv pip install ./simrecon-0.1.0-py3-none-any.whl
. .venv/bin/activate
python -m simrecon.demo
```

Expect these results, rounded for display.

```text
Matched noiseless simulation (ce08-matched-recovery-v1)
Signed image shape (time, z, y, x) = (1, 4, 16, 16)
Output pitch (x, y, z) = (0.5, 0.5, 1) µm
Signed range = [-2.3061, 3.1991] calibrated-differential-detector-count
Relative L2 error vs independent truth = 0.773% (limit 3.5%)
Same-exposure average relative L2 error = 66.845%
```

## Inspect the arrays

Use [`reconstruct_summary`](reconstruction-summary.md) for the same signed image
with compact diagnostics. The [full example](../../examples/reconstruct_simulated.py)
uses `reconstruct_workflow` to retain the intermediate stages.

```python
import numpy as np
from simrecon import reconstruct_summary
from simrecon.demo import check_recovery, load_example

specimen, settings, truth, average = load_example()
result = reconstruct_summary(specimen, **settings)
z = 2  # z = 0 µm
exposure = specimen[0, 0, 0, z]
signed_slice = result.image[0, z]
print(exposure.shape, signed_slice.shape)  # (8, 8) (16, 16)
print(signed_slice[0, 0], truth[z, 0, 0], average[z, 0, 0])
print(result.carriers_cyc_um, result.modulation)

error = check_recovery(result.image)
average_error = np.linalg.norm(average - truth) / np.linalg.norm(truth)
print(f"Reconstruction {error:.3%}, average {average_error:.3%}")
```

| Array | Type and shape | Meaning |
| --- | --- | --- |
| `specimen` | float32 (1, 1, 5, 4, 8, 8) | Differential counts in (time, direction, phase, z, y, x) order at 1 µm pitch on all spatial axes |
| `result.image` | float64 (1, 4, 16, 16) | Signed calibrated counts in (time, z, y, x) order |
| `truth`, `average` | float64 (4, 16, 16) each | Density contrast in density units/µm³ on the output (z, y, x) grid |

The first output sample at this depth is about −1.874, close to the true −1.875.
Negative values mean the specimen is dimmer than its reference. The simulation
digitizes their analog difference once. With five phases, gain 0.8 and a
twofold lateral zoom, the output scale is `5 × 0.8 / 2² = 1` calibrated count
per density unit/µm³. This fixed conversion is specific to this simulation.

The conventional image uses the same exposures. The generator corrects counts
as `2 × (raw − 7 − 3)`, averages the five phases, divides by 0.8 and uses
Fourier interpolation to reach the output grid. It applies no deconvolution.

## What the check measures

The settings supply the camera corrections, optics, uniform phases, matched
optical transfer and a known carrier of (0.125, 0) cycles/µm. Carrier search
is off. The workflow fits complex modulation and uses a Wiener parameter of
0.002. The dimensionless radial transfer `ce08-matched-recovery-v1-matched-transfer`
has shape (3, 10, 8) in (order, radius, axial frequency) order, with radial
and axial steps of 0.125 and 0.25 cycles/µm.

[`check_recovery`](../../src/simrecon/demo.py) expects a plain finite float64
NumPy array in the exact output shape. It returns the relative Euclidean
error `norm(image[0] - truth) / norm(truth)` over all four planes. Error must be
at most 0.035, with a minimum below −0.5 and a maximum above 0.5. Failure raises
`ValueError`. The check reads fresh truth and never aligns, rescales or clips
the image. Call `load_example()` again for fresh arrays and settings.

This is one noiseless, matched simulation. The source is constant along z,
so the check cannot establish axial recovery. It gives no experimental
resolution, noise performance or historical executable guarantee. See the
[matched study](../reports/c-equivalence-independent-acceptance.md) for the
separate numerical and spatial frequency tests.

## Reproduce the data

The [registered case](../../tests/data/ce08-matched-recovery-v1.json) and
[independent acquisition model](../../tests/ce08_recovery_model.py) come from
revision `423bedada0e28f8e48acc01597151aad4cffe7a3`. The model applies the
illumination and optics before sampling the detector. It evaluates truth
directly from the continuous source modes on the finer output grid.

This release includes the [archive recipe](../../tests/demo_fixture.py) and
[frozen arrays](../../src/simrecon/demo_data.npz) under the project
[MIT license](../../LICENSE). To regenerate all four arrays in memory and compare
them with the archive without overwriting it, run from this release's checkout.

```sh
uv run --locked python -m pytest -q tests/test_installed_demo.py::test_archive_matches_independent_acquisition
```

The [test](../../tests/test_installed_demo.py) requires exact counts and transfer
samples and allows bounded floating-point differences for truth and average.
The installed loader checks the packaged archive's SHA-256 digest before reading
its numeric arrays. The archive contains no reconstructed image.
