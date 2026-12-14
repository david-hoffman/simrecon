# SIMrecon public operations

## How do I try this?

- [Install SIMrecon](../../README.md#install-and-run-the-quick-start), then run
  `python -m simrecon.demo` from any directory. The [demo guide](installed-demo.md)
  shows how to load NumPy arrays, inspect a signed slice and compare both the
  reconstruction and the same-exposure average with independent truth.
- The [demo module](../../src/simrecon/demo.py) provides `load_example` and
  `check_recovery` under `simrecon.demo`. The [tests](../../tests/test_installed_demo.py)
  exercise both workflow entries on this one matched simulation. For larger
  examples with fitted carriers, see the [simulation study](../studies/simulation-capstone/README.md).
- To follow a call into the code, try the [two worked routes](#how-can-i-check-or-extend-an-operation)
  or look up a name in the [operation map](#where-does-each-operation-run).

## How do I reconstruct my files?

**Already have arrays?** Pass specimen counts in `(time, direction, phase, z, y, x)`
order. Supply either bead counts in `(phase, z, y, x)` order with calibration
settings or a matching optical transfer function (OTF). The
[workflow example](c-workflow.md) shows how to specify acquisition, optics,
carrier, filtering and identities. Use `reconstruct_summary` for compact
diagnostics or `reconstruct_workflow` to inspect all stages. Both return a signed
`(time, z, y, x)` image and coordinates in micrometres.
For specimens with the same optics and spacing, [reuse an instrument
profile](instrument-profiles.md) and inspect the settings chosen for each run.

**Starting with Priism MRC files?** Follow the [synthetic file example](raw-acquisition-declarations.md#explicitly-compose-an-mrc-read).
Use `inspect`, then `harmonize` with your plane order and sampling. For a complete
read, reshape `read(...).data` to `info.shape` and pass the named axes to
`declare_acquisition`. Supply that `RawAcquisition` to the workflow. Select
`channel_index` whenever a channel axis exists, even for a single channel.
Check the [workflow input restrictions](../contracts/c-equivalence-workflow-v1.md#21-specimen-and-single-channel-selection)
first. The example demonstrates layout only. Its unequal lateral pitches would
fail the workflow's single `dxy_um` requirement.

**Viewing in Fiji?** [Save and measure a signed reconstruction](fiji-reconstruction.md)
with `simrecon.fiji.export_reconstruction_imagej` and a summary or full workflow
result. To [view raw illumination settings](imagej-export.md#fiji-importer-options),
pass a resolved acquisition file description to `export_imagej`.

**Real data.** The [owner's raw file observations](../architecture/owner-mrc-observations.md#raw-acquisition)
show why nine sections can mean three orientations × three phases. The files
are private. There is no public end-to-end experimental reconstruction example here.

## Where does each operation run?

Import these names from [`simrecon`](../../src/simrecon/__init__.py). Each
operation links to its definition and each result to its input/output contract.
The examples, equations or format conventions and tests give separate ways to
check a call. Internal helpers can move. The old `reconstruct`, `reconstruct_volume`
and `prepare_otf` names in [historical material](../MIGRATION-ROADMAP.md) are retired.

### Reconstruct a signed image

Both workflow entries report [`WorkflowError`](../../src/simrecon/workflow/result.py#L18)
with stage and available time/direction context. For acquisition, known reconstruction
and both workflow entries, the [current allocation rules](../contracts/wide-allocation-domain-v1.md)
describe representable sizes. Available memory can still limit a run.

| Operation | Result and contract | Example and mathematics | Representative test and limit |
| --- | --- | --- | --- |
| [`reconstruct_workflow`](../../src/simrecon/workflow/reconstruct.py#L45) | [`WorkflowReconstruction`](../contracts/c-equivalence-workflow-v1.md) | [Synthetic counts](../../examples/reconstruct_simulated.py) · [stage equations](../architecture/reconstruction-walkthrough.md) | [Matched recovery](../../tests/test_c_independent_matched_recovery.py#L73) uses known carriers. |
| [`reconstruct_summary`](../../src/simrecon/workflow/reconstruct.py#L574) | [`ReconstructionSummary`](../contracts/reconstruction-memory-v1.md) | [Compact diagnostics](reconstruction-summary.md) · [same image equations](../architecture/reconstruction-walkthrough.md#assemble-the-signed-image) | [Full vs compact](../../tests/test_reconstruction_summary.py#L328) checks retained results. Omitted histories require a rerun. |

### Prepare exposures and fit or supply parameters

| Operation | Result and contract | Example and mathematics | Representative test and limit |
| --- | --- | --- | --- |
| [`prepare_bands`](../../src/simrecon/acquisition/preparation.py#L638) | [`PreparedBands`](../contracts/c-equivalence-preprocessing-v1.md) | [3D counts](c-preparation.md) · [phase separation](../architecture/reconstruction-walkthrough.md#band-separation-phase-measurements-to-quadratures) | [Harmonic signs](../../tests/test_c_preparation.py#L304). Requires integer zoom and at least two z planes. |
| [`prepare_acquisition_bands`](../../src/simrecon/acquisition/modes.py#L507) | [`AcquisitionBands` with `ModeEvent` trace](../contracts/c-equivalence-acquisition-modes-v1.md) | [2D example](c-acquisition-modes.md) · [phase and drift](../architecture/reconstruction-walkthrough.md#selected-acquisition-extensions) | [Phase policies](../../tests/test_c_acquisition_preparation.py#L130). Declare 2D or 3D explicitly. |
| [`reinterpret_2d_planes`](../../src/simrecon/acquisition/layout.py#L377) | [`TwoDPlaneInputs`](../contracts/c-equivalence-acquisition-modes-v1.md#31-literal--2d-regrouping-and-the-public-layout-helper) | [Example call](../../tests/test_c_acquisition_composition.py#L106) · [section mapping](../contracts/c-equivalence-acquisition-modes-v1.md#31-literal--2d-regrouping-and-the-public-layout-helper) | [Exposure labels](../../tests/test_c_acquisition_composition.py#L97). Direction-major regrouping can mix nominal z planes. |
| [`estimate_parameters`](../../src/simrecon/reconstruction/parameter_estimation.py#L1059) | [`EstimatedParameters`](../contracts/c-equivalence-carrier-modulation-v1.md) | [Per-time fits](c-parameter-estimation.md#pass-time-specific-estimates-to-known-parameter-reconstruction) · [overlap and search](../architecture/reconstruction-walkthrough.md#carrier-and-modulation-estimation) | [Search trace](../../tests/test_c_estimation_search.py#L32). A finite search gives no global optimum guarantee. |
| [`reconstruct_known`](../../src/simrecon/reconstruction/known_parameters.py#L992) | [`KnownReconstruction`](../contracts/c-equivalence-known-parameters-v1.md) or [`KnownReconstruction32`](../contracts/single-known-reconstruction-v1.md) | [Supplied parameters](c-known-reconstruction.md) · [filter](../architecture/reconstruction-walkthrough.md#filter-the-native-bands) · [assembly](../architecture/reconstruction-walkthrough.md#assemble-the-signed-image) | [3D assembly](../../tests/test_c_known_assembly.py#L27) and [mixed precision](../../tests/test_single_known_assembly.py#L106). Neither fits carriers or modulation. |
| [`declare_prepared_bands32`](../../src/simrecon/reconstruction/single_known.py#L349) | [`PreparedBands32`](../contracts/single-known-reconstruction-v1.md) | [Example arrays](../../tests/single_known_fixture.py#L127) · [storage and scale](../contracts/single-known-reconstruction-v1.md#2-preparedbands32-declaration-without-preparation) | [Snapshot](../../tests/test_single_known_boundary.py#L98). Supply prepared bands for [stationary 3D](c-known-reconstruction.md#opt-in-single-storage-known-reconstruction) with `precision="single-mixed-v1"` on `reconstruct_known`. |

`prepare_bands` reports [`SimreconError`](../../src/simrecon/models.py#L10).
The two acquisition-mode operations use [`AcquisitionModeError`](../../src/simrecon/acquisition/layout.py#L58),
estimation uses [`ParameterEstimationError`](../../src/simrecon/reconstruction/parameter_estimation.py#L76)
and known reconstruction and its single-precision declaration use
[`ReconstructionError`](../../src/simrecon/reconstruction/known_parameters.py#L63).
The [acquisition modes contract](../contracts/c-equivalence-acquisition-modes-v1.md)
also covers the extended fitting, filtering and bead preparation modes.

### Prepare or sample an optical transfer

All three report [`OtfError`](../../src/simrecon/optical_transfer.py#L51),
a direct subclass of `ValueError` outside the
`SimreconError` hierarchy. Use a prepared transfer directly as `prepared.transfer`.

| Operation | Result and contract | Example and mathematics | Representative test and limit |
| --- | --- | --- | --- |
| [`prepare_bead_otf`](../../src/simrecon/optical_transfer.py#L1474) | [`PreparedOtf`](../contracts/c-equivalence-optical-transfer-v1.md) | [Bead counts](c-optical-transfer.md) · [sphere compensation](../architecture/reconstruction-walkthrough.md#optical-transfer-explicit-tables-or-bead-calibration) | [Bead to sample](../../tests/test_c_otf.py#L268). A zero compensation divisor is unsupported. |
| [`declare_otf`](../../src/simrecon/optical_transfer.py#L299) | [`OpticalTransfer`](../contracts/c-equivalence-optical-transfer-v1.md#public-entries-and-value-records) | [Radial example](c-optical-transfer.md#declare-and-sample-a-table) · [table conventions](../architecture/reconstruction-walkthrough.md#optical-transfer-explicit-tables-or-bead-calibration) | [Unscaled copy](../../tests/test_c_otf.py#L456). Complete samples must be exactly representable as complex64. |
| [`sample_otf`](../../src/simrecon/optical_transfer.py#L550) | [complex128 array](../contracts/c-equivalence-optical-transfer-v1.md#public-entries-and-value-records) | [Signed axial index](c-optical-transfer.md#declare-and-sample-a-table) · [interpolation](../contracts/c-equivalence-optical-transfer-v1.md#sampling-operation-map-and-actual-stencils) | [Radial seam](../../tests/test_c_otf.py#L472). Even zero-weight neighbors need valid addresses. |

### Read, declare, convert or view acquisitions

These operations report [`SimreconError`](../../src/simrecon/models.py#L10)
for domain errors. File access can raise `OSError`. Both writers require a new
destination and can leave a partial file on failure.

| Operation | Result and contract | Example and convention | Representative test and limit |
| --- | --- | --- | --- |
| [`inspect`](../../src/simrecon/io/priism.py#L33) | [`DatasetInfo`](../contracts/mrc-conversion-v1.md#public-python-responsibilities) | [Open a file](raw-acquisition-declarations.md#explicitly-compose-an-mrc-read) · [Priism header](../contracts/mrc-conversion-v1.md#legacy-subset-byte-expectations) | [Header only](../../tests/test_mrc_conversion.py#L144). Acquisition order can remain unknown. |
| [`harmonize`](../../src/simrecon/io/metadata.py#L47) | [`DatasetInfo`](../contracts/mrc-conversion-v1.md#public-python-responsibilities) | [Set axes](raw-acquisition-declarations.md#explicitly-compose-an-mrc-read) · [configuration](../contracts/mrc-conversion-v1.md#acquisition-configuration) | [Overrides](../../tests/test_mrc_conversion.py#L300). Metadata resolution applies no pixel correction. |
| [`read`](../../src/simrecon/io/pixels.py#L30) | [`DataBlock`](../contracts/mrc-conversion-v1.md#public-python-responsibilities) | [Select planes](raw-acquisition-declarations.md#explicitly-compose-an-mrc-read) · [canonical order](../contracts/mrc-conversion-v1.md#acquisition-configuration) | [Reordering](../../tests/test_mrc_conversion.py#L276). A full selection allocates all planes. |
| [`declare_acquisition`](../../src/simrecon/acquisition/declarations.py#L202) | [`RawAcquisition`](../contracts/raw-acquisition-declarations-v1.md) | [Synthetic array](raw-acquisition-declarations.md#declare-a-synthetic-array) · [axis order](../contracts/raw-acquisition-declarations-v1.md#explicit-array-layout-and-kind) | [Sample bytes](../../tests/test_raw_acquisition_declarations.py#L223). Declared phases need separate scientific verification. |
| [`write`](../../src/simrecon/io/mrc_writer.py#L120) | [`WriteReport`](../contracts/mrc-conversion-v1.md#public-python-responsibilities) | [Conversion call](../contracts/mrc-conversion-v1.md#command-line-interface) · [MRC and HDF5](../contracts/mrc-conversion-v1.md#modern-output-and-extension-v1) | [Float32 bits](../../tests/test_mrc_conversion.py#L289). Streams the whole resolved source. Modern MRC is output only. |
| [`export_imagej`](../../src/simrecon/io/imagej.py#L66) | [`ImagejWriteReport` with `ImagejSeries`](../contracts/imagej-export-v1.md#public-interface) | [Fiji example](imagej-export.md) · [series order](../contracts/imagej-export-v1.md#axis-and-plane-mapping) | [Reader check](../../tests/test_imagej_export.py#L546). Keep the original for opaque extension bytes. |

The [command-line interface](../../src/simrecon/cli.py) exposes
[`simrecon inspect` and `simrecon convert`](../contracts/mrc-conversion-v1.md#command-line-interface)
and [`simrecon export-imagej`](imagej-export.md). Reconstruction uses Python.

## What does the evidence establish?

- **Exact storage.** The [MRC word test](../../tests/test_mrc_conversion.py#L289)
  compares pixel bits after byte-order conversion. [Fiji interoperability](../reports/imagej-export-interop.md)
  distinguishes raw stored bits from viewer values, where NaN payloads can change.
- **Numerical agreement.** The [full-table sampling control](../reports/c-otf-control.md)
  uses an independent polynomial and a fixed absolute error bound of `5e-12`
  transfer units for its grid. This gives no universal tolerance or historical
  C executable comparison.
- **Simulated recovery.** The [matched studies](../reports/c-equivalence-independent-acceptance.md)
  compare the workflow with an independent numerical expectation and separately
  compare recovered modes with noiseless periodic source truth. Carrier search
  was disabled. The [cell and bead study](../studies/simulation-capstone/README.md)
  fits carriers and averages the same exposures for comparison. Each noisy case
  uses one draw.
- **Experimental validation.** File observations, finer output pixels and simulated
  separation cannot establish resolution on a microscope. That needs measured
  data, corresponding calibration and an independent reference.

## How can I check or extend an operation?

1. **Complete reconstruction.** Follow the [example](../../examples/reconstruct_simulated.py)
   into [workflow execution](../../src/simrecon/workflow/reconstruct.py#L333).
   It resolves the supplied transfer, prepares bands, fits modulation and calls
   `reconstruct_known` per time. Compare the [signed image equations](../architecture/reconstruction-walkthrough.md#assemble-the-signed-image)
   with the [matched test](../../tests/test_c_independent_matched_recovery.py#L73),
   which checks a `(1, 4, 16, 16)` image against independent expectations.
2. **One transfer query.** Trace the [radial example](c-optical-transfer.md#declare-and-sample-a-table)
   through [frequency conversion](../../src/simrecon/optical_transfer.py#L648)
   and the [four sample addresses](../../src/simrecon/optical_transfer.py#L448).
   The axial index `-1` lands halfway across the last-to-first seam. Check the
   expected `3.55 - 0.35j` against the example and the same interpolation rule
   in the [seam test](../../tests/test_c_otf.py#L472).

For contributions, read the [working instructions](../../AGENTS.md) and
[project setup and checks](../PROJECT.md#commands-and-evidence). When exports
change, compare the rows and associated types with `simrecon.__all__`. Update
the affected row, example, evidence limits and entry links. Follow each changed
link, including headings and source lines, and run the representative tests.
