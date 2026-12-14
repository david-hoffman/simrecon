# Reuse one instrument profile across specimens

Use `simrecon.profile` when several specimens share the same detection optics
and pixel spacing. Save those five measurements once. For each specimen,
supply its counts, identity, processing choices and one calibration source.
Each call runs the [full workflow](c-workflow.md) independently.

## Prepare a transfer once and use it twice

Run this Python example in an empty directory with
[SIMrecon installed](installed-demo.md). It creates `instrument.json` using
exclusive creation. If that file exists, choose another name or load it with
`loads_profile(path.read_text(encoding="utf-8"))` after verifying its settings.

The first call prepares an optical transfer function (OTF) from raw bead counts.
The second reloads the profile and explicitly reuses the first call's
`PreparedOtf` in memory. The simulated specimen arrays have axes
`(time, direction, phase, z, y, x)`. Their 1 µm pixels and 1 µm axial steps
differ from the bead stack's 0.25 µm pixels and 0.75 µm steps.

```python
from pathlib import Path

import numpy as np

from simrecon.profile import dumps_profile, loads_profile, reconstruct_with_profile

hardware = {
    "version": 1,
    "optics": {"wavelength_nm": 500, "numerical_aperture": 0.125, "immersion_index": 1.33},
    "sampling": {"dxy_um": 1.0, "dz_um": 1.0},
}
path = Path("instrument.json")
with path.open("x", encoding="utf-8") as file:
    file.write(dumps_profile(hardware))

# Two synthetic specimens with a bright spot at different positions.
_, _, phase, z, y, x = np.indices((1, 1, 5, 2, 16, 16))
angle = 2 * np.pi * (x / 8 + phase / 5)
pattern = 1 + 0.5 * np.cos(angle) + 0.25 * np.cos(2 * angle)
first = (10 + (1 + z) * np.exp(-((x - 5) ** 2 + (y - 6) ** 2) / 8) * pattern).astype(np.float32)
second = (10 + (2 - z) * np.exp(-((x - 9) ** 2 + (y - 8) ** 2) / 6) * pattern).astype(np.float32)

# Synthetic bead counts in (phase, z, y, x), independently sampled.
beads = np.zeros((5, 2, 32, 32))
beads[:, :, 16, 16] = np.outer([12, 8, 3, 6, 9], [1, 2])
calibration = {
    "raw": beads,
    "identity": {"id": "bead-A", "intensity_unit": "counts"},
    "settings": {
        "dxy_um": 0.25,
        "dz_um": 0.75,
        "linespacing_um": 4.0,
        "wavelength_nm": 500,
        "numerical_aperture": 0.125,
        "immersion_index": 1.33,
        "background_counts": 0.0,
        "compensate_bead": False,
        "fix_axial_axis": False,
    },
}
acquisition = {
    "acquisition_mode": "3d",
    "norders": 3,
    "phase_policy": "uniform",
    "background": 10.0,
    "lateral_zoom": 1.0,
    "axial_zoom": 1,
    "equalize": False,
    "edge_pixels": 0,
}
carrier = {"linespacing_um": 4.0, "phase_start_angle_rad": 0.0, "search_carriers": False}

a = reconstruct_with_profile(
    first,
    profile=hardware,
    acquisition=acquisition,
    carrier=carrier,
    filtering={"wiener": 0.1},
    specimen_identity={"id": "slide-A", "intensity_unit": "counts"},
    calibration=calibration,
)
saved = loads_profile(path.read_text(encoding="utf-8"))
b = reconstruct_with_profile(
    second,
    profile=saved,
    acquisition=acquisition,
    carrier=carrier,
    filtering={"wiener": 0.2, "output_taper": "cosine"},
    specimen_identity={"id": "slide-B", "intensity_unit": "counts"},
    transfer=a.workflow.calibration,
    transfer_identity={"id": "bead-A-otf", "intensity_unit": "dimensionless-transfer"},
)

assert a.profile_sha256 == b.profile_sha256
print(a.profile_sha256)
for run in (a, b):
    print(run.workflow.image.shape, run.overrides)
    for choice in run.choices:
        if choice.path.endswith(("dxy_um", "output_taper")):
            print(choice.path, choice.value, choice.unit, choice.source)
```

Both signed images have shape `(1, 2, 16, 16)` in `(time, z, y, x)` order.
Both calls use the same hardware. Their specimen counts and Wiener parameters
differ. The example uses nominal carriers and synthetic counts to illustrate
the interface. Use measured inputs and suitable processing settings for a real
experiment. This example establishes no recovery or resolution claim.

## Read the choices

`ProfileRun.choices` contains immutable records with a dotted path, resolved
value, unit and source. For example, the two calls above report these choices.

| Path | Value | Unit | First source | Second source |
| --- | --- | --- | --- | --- |
| `acquisition.dxy_um` | 1.0 | µm | profile | profile |
| `calibration.settings.dxy_um` | 0.25 | µm | run | prepared |
| `calibration.settings.background_policy` | scalar | label | derived | prepared |
| `filtering.output_taper` | cosine | label | default | override |

A required setting supplied for this run has source `run`. An omitted option
uses the workflow's `default`. Explicit optional arguments count as `override`
even when equal to the default or explicitly set to `None`. For example, only
`b.overrides` includes `filtering.output_taper`. Fresh bead preparation derives
the background policy. The second call reports all upstream bead settings as
`prepared`. Units include µm, nm, rad, px, counts, orders and bins. A unit of
`1` indicates a dimensionless quantity or switch, and `label` marks a named
option or clock unit.

The choices cover acquisition, optics, carrier, filtering, plane policy, clock
unit and the bead settings reported by the workflow. Array settings reuse the
workflow's immutable snapshots. Keep `run.workflow`, the full
`WorkflowReconstruction`, to inspect the signed `image`, coordinates,
`parameters.carriers_cyc_um`, `parameters.modulation`, `effective_wiener` and
`trace`. See `source_declarations` for identities, `input_identities` for array
hashes including supplied camera maps and consumed transfer, and
`resolved_settings` for derived shapes and calibration selection. Stage buffers
retain their [usual ownership and mutability](../contracts/c-equivalence-workflow-v1.md).

## What the JSON identifies

Version 1 requires exactly the nested plain Python dictionaries shown in
`hardware`, with string keys. Use the integer `1` for `version` and an integer
wavelength from 1 to 32767 nm. The immersion index must be between 1 and 2
inclusive. Numerical aperture must be positive and at most the index.
`dxy_um` must be positive. A zero `dz_um` means undeclared axial spacing and
is allowed only for 2D runs that permit it. Use positive spacing for 3D.

The other four numbers accept built-in integers or floats within finite
float32 magnitude. Normalization uses binary64 floats, so decimals and large
integers can round. Both signs of zero become positive zero. Booleans, NumPy
scalars, strings, duplicate keys, extra fields and unsupported versions fail.
Keep file names, source identities, arrays, calibration and processing options
outside the profile. The library only converts between dictionaries and JSON
text. The caller chooses whether and where to save it.

`run.profile_json` is the normalized, indented output of `dumps_profile`.
`run.profile_sha256` is the hexadecimal SHA-256 digest of its UTF-8 bytes.
Whitespace and key order in the input JSON do not affect the hash.
It identifies the hardware declaration alone. Record the run's inputs,
settings and software version separately for reproduction.

## Correct a rejected declaration

- Remove `optics=`, `acquisition["dxy_um"]` and `acquisition["dz_um"]` from the
  call even when they match the profile. For a different instrument setup,
  edit a fresh copy from `loads_profile(a.profile_json)` and save it separately.
- Supply either `calibration` or `transfer`. Raw beads need their own
  `dxy_um`, `dz_um`, `linespacing_um`, all three optical settings and a source
  identity. Obtain these from the calibration, including when the pitches match.
- Supply `transfer_identity` on **every** transfer call. An `OpticalTransfer`
  also requires matching `transfer_identity["optics"]`. A `PreparedOtf`
  already carries optics. If those differ, check the specimen profile and
  choose or prepare a transfer measured with matching optics. Changing the
  identity cannot correct a mismatched calibration.

Profile and declaration errors raise `ValueError`. Scientific failures retain
their [workflow error and stage context](c-workflow.md). See the
[operation guide](public-operations.md) for the direct array APIs and
[workflow contract](../contracts/c-equivalence-workflow-v1.md) for all
settings and the decoded transfer section format.
