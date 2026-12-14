# Library design: explicit file and array operations

**Version 1.0.** [PROJECT.md](../PROJECT.md) is the canonical project record.
The [public operation guide](../usage/public-operations.md) links the current
functions, records and errors to their contracts, examples and tests.

The array boundary supports specimen preparation, empirical transfers, finite
carrier/modulation estimation and known-parameter native filtering/assembly under
their source-derived contracts. The explicit workflow composes those operations
from specimen and calibration declarations or accepted transfers. Neutral file
reading and acquisition declaration remain separate caller operations.
The [C-equivalence roadmap](../plans/c-equivalence-roadmap.md) replaces the earlier
numerical design. The approved functional architecture and neutral adapters
remain; they authorize no additional scientific feature. The historical proposal
below retains its original pending-approval language and old candidate claims.

## Retained operations

| Function | Responsibility | Public contract |
|---|---|---|
| `inspect` | Describe a supported Priism source without loading pixels. | [MRC conversion](../contracts/mrc-conversion-v1.md) |
| `read` | Decode an explicitly selected image block with scoped file resources. | [MRC conversion](../contracts/mrc-conversion-v1.md) |
| `harmonize` | Resolve declared metadata, layout and overrides without scientific correction. | [MRC conversion](../contracts/mrc-conversion-v1.md) |
| `write` | Stream a described source to modern MRC with pixel and metadata preservation. | [MRC conversion](../contracts/mrc-conversion-v1.md) |
| `declare_acquisition` | Own a bit-preserving caller array and explicit acquisition declarations. | [Acquisition declarations](../contracts/raw-acquisition-declarations-v1.md) |
| `export_imagej` | Produce a supported Priism acquisition's OME-BigTIFF viewing copy. | [ImageJ export](../contracts/imagej-export-v1.md) |
| `prepare_bands` | Produce native quadratures and scalar noise factors from declared exposures. | [CE02 preparation](../contracts/c-equivalence-preprocessing-v1.md) |
| `prepare_bead_otf`, `declare_otf`, `sample_otf` | Prepare, declare and sample complete complex transfer records. | [CE03 transfers](../contracts/c-equivalence-optical-transfer-v1.md) |
| `estimate_parameters` | Estimate per-time carriers/modulation with the finite source procedure and immutable overlap/trace diagnostics. | [CE05 estimation](../contracts/c-equivalence-carrier-modulation-v1.md) |
| `reconstruct_known` | Filter native bands and assemble a signed real image with supplied parameters. | [CE04 filtering/assembly](../contracts/c-equivalence-known-parameters-v1.md) |
| `declare_prepared_bands32` | Declare prepared bands for stationary 3D `reconstruct_known` with `precision="single-mixed-v1"`. | [Single-precision profile](../contracts/single-known-reconstruction-v1.md) |
| `prepare_acquisition_bands`, `reinterpret_2d_planes` | Prepare selected 2D/3D modes and explicitly adapt literal plane streams. | [CE06 acquisition modes](../contracts/c-equivalence-acquisition-modes-v1.md) |
| `reconstruct_workflow` | Select the declared calibration/transfer, prepare acquisition bands, estimate parameters and reconstruct each effective time. | [CE07 workflow](../contracts/c-equivalence-workflow-v1.md) |
| `reconstruct_summary` | Return the same signed image and coordinates with fitted parameters and compact diagnostics. | [Summary result](../contracts/reconstruction-memory-v1.md) |

The thin command-line interface (CLI) offers `simrecon inspect`, `simrecon convert`
and `simrecon export-imagej` through the same public boundaries. `delivery doctor`
and verification tools remain delivery infrastructure. No neutral entry point
implicitly calls correction, calibration, phase separation, estimation, simulation
or reconstruction. The scientific entries are explicit pure array/value calls. The workflow returns
the signed image, coordinates, settings, identities and actual stage records.
It introduces no file decoder, result writer or reconstruction CLI.
Retired records/functions/modules remain unavailable through aliases or alternate
entry points. Known-parameter mathematical agreement supplies no historical
binary agreement, physical recovery or resolution claim.

## Source packages

The [root `simrecon` package](../../src/simrecon/__init__.py) exports the public
functions, records and errors. The source packages group modules by responsibility:

- [`io/`](../../src/simrecon/io/) contains Priism inspection/decoding, selected
  pixel reads, metadata resolution, MRC writing and ImageJ export. The
  [file reading path](data-flow.md#follow-the-file-path-in-source) links their
  entry points and the existing data-safety limits.
- [`acquisition/`](../../src/simrecon/acquisition/) contains declarations, native
  preparation, layout, drift and acquisition-mode composition.
- [`optical_transfer.py`](../../src/simrecon/optical_transfer.py) contains the
  intact transfer declaration, sampling and bead-preparation implementation.
  Its named operations expose literal radial/full interpolation, bead centering,
  phase separation, radial projection, support masking and quadrature combination;
  the [optical-transfer walkthrough](reconstruction-walkthrough.md#optical-transfer-explicit-tables-or-bead-calibration)
  links those operations and their conventions.
- [`reconstruction/`](../../src/simrecon/reconstruction/) contains finite
  parameter estimation and known-parameter filtering/assembly.
- [`workflow/`](../../src/simrecon/workflow/) contains orchestration, adapters,
  configuration, identities, results/errors and transfer selection. The
  [workflow reading path](data-flow.md#follow-the-workflow-in-source) follows
  the named adapters, validation, transfer, identity and contextual-error operations.
- [`models.py`](../../src/simrecon/models.py) owns neutral records and the common
  error; [`cli.py`](../../src/simrecon/cli.py) exposes the neutral file commands.

These module paths and their helpers are implementation details. Minimal package
initializers add no aggregate exports. Numerical records stay with their producing
domains, and the scientific dependency direction remains acyclic. Product modules
have no dependency on the separate `simrecon_devtools` development package.
The [walkthrough](reconstruction-walkthrough.md) links each scientific operation;
the [module map](../plans/human-readable-restructure.md#explicit-old-to-new-module-map)
retains the complete old-to-new correspondence. No kernels are extracted or
numerically simplified by these moves.

## Values, metadata and file resources

`DatasetInfo` describes a source, named axes, shape, dtype, sampling, original
metadata, provenance and unresolved fields. `DataBlock` pairs selected pixels
with matching metadata and indices. `RawAcquisition` holds owned array storage
and explicit declarations. The write and ImageJ report records describe completed
neutral operations. These records carry no long-lived open handle or changing
processing session. Metadata is treated as values; NumPy storage remains mutable.

Acquisition counts are data rather than fixed scientific constants. Resolve
plane ordering and units through explicit contract-supported configuration.
Inspection may report unknown fields. Overrides cannot validate truncated payloads
or impossible dimensions. Preserve original values and opaque metadata without
assigning invented scientific meaning. Nominal phase labels are declarations,
not measured phases or an implicit instruction to run a separator.

The MRC writer preserves pixels, original metadata and override provenance in a
versioned HDF5 extension. Modern MRC input decoding remains outside the supported
intake boundary. The ImageJ adapter instead writes one X/Y/Z/channel/time series
per orientation/phase pair. Its viewing copy preserves opaque-extension identity
and digest rather than all opaque bytes; keep the original source. Its
[current guide](../usage/imagej-export.md) and
[interoperability evidence](../reports/imagej-export-interop.md) define supported
formats, pinned-reader behavior and preservation limits.

Selected-block file reads and streamed writes bound pixel memory by the selected
block. Metadata can grow with acquisition size. `declare_acquisition` owns a full
array copy and promises no whole-volume memory bound. Chunked I/O establishes no
future numerical-transform memory guarantee. The retained M25 conversion check
and its 33,554,432-byte increment limit are defined in [PROJECT](../PROJECT.md).

## Replacement science and historical design

The [common C-equivalence contract](../contracts/c-equivalence-common-v1.md) governs
the selected numerical inputs, units, transforms, support, signs, scales and
finite decisions. A proposed primitive supplies no active workflow until its approved
public composition and independent acceptance are complete. NumPy/SciPy remain
locked dependencies; the active scientific entries are listed above. No alternative
estimator, hidden normalization or unsupported C branch is adopted here.

The original design is preserved verbatim below from
`8f6b35ceda362944f00de44acbf7098989f157e4:docs/architecture/library-design.md`.
Its proposed scientific pipeline and old examples are historical context.

<details>
<summary>Historical architecture proposal and earlier candidate status</summary>

# Proposed pristine library design

**Version 1.0** Git versions revisions. Approval pending. [PROJECT.md](../PROJECT.md) is the canonical project decision record; this document supplies its design detail.

[UML data flow](data-flow.md) shows how these responsibilities exchange data, with file access separated from pure functions. The subsequent [MRC public contract proposal](../contracts/mrc-conversion-v1.md) makes the first file-source boundary concrete, including explicit acquisition config and a documented modern output extension. The [task read-back](../tasks/mrc-conversion.md) proposes its exact scope, scenarios and allowance; approval is pending.

The historical [reconstruction placeholder](../tasks/reconstruction-placeholder.md) is superseded by the separately authorized [known-parameter first-harmonic 2D contract](../contracts/known-parameter-reconstruction-v1.md). Its public `reconstruct(images, *, otf, phases_rad, wavevectors_per_um, modulation, brightness, regularization, apodization)` returns `Reconstruction2D`; [usage](../usage/reconstruction.md) and the [actual comparison](../reports/reconstruction-comparison.md) explain its full complex transfer and fractional interpolation limits. This is an owner-authorized stacked candidate above verified, independently reviewed, unmerged calibration PR #7; candidate acceptance and owner integration remain pending. First-slice conversion writes harmonized data directly and does not call reconstruction or require OTF input.


Recommend a functional Python library using NumPy arrays and small explicit metadata records, with bounded file access. Retain SciPy for later approved numerical operations. Use the existing Python 3.13/uv scaffold and macOS/Linux checks initially; broadening Python/platform support is a separate packaging decision. [The intake comparison](../tasks/architecture-intake.md#design-comparison) also considers xarray/Dask and a compiled core with Python bindings.

The public boundary has four operations: `inspect` reads metadata without loading pixels; `read` loads a selected block; `harmonize` resolves metadata/layout for file or caller-provided arrays; `write` saves a block or streams a described source. These are responsibilities, not approved signatures. The command-line interface (CLI) is a thin front end to the same functions, initially exposing inspection and conversion with explicit selection/profile/metadata options. Library and CLI must share validation and errors. Future reconstruction functions receive image blocks, calibration, and operation-specific parameters explicitly.

Use two small value records: `DatasetInfo` describes source, data kind, named axes, dimensions, stored dtype, sampling, acquisition metadata, provenance, and unresolved fields; `DataBlock` holds a selected NumPy array and its corresponding metadata/index selection. Descriptors carry no open file handles and do not cache processing state. Parameters are separate operation-specific records, not an image object's changing settings. Pure metadata/numerical functions return results and do not mutate caller-owned arrays. File reads/writes and scoped resource lifetimes form the explicit side-effect boundary. Internal scratch buffers may be reused within a call; frozen metadata does not make NumPy storage deeply immutable.

Model acquisition axes by name (`time`, `channel`, `orientation`, `phase`, `z`, `y`, `x`) and explicit source layout. Counts are data, not fixed constants. Preserve incomplete/irregular acquisitions as explicit mappings or unresolved information; do not silently invent a rectangular acquisition. A raw block selected for one channel/time point can have `(orientation, phase, z, y, x)` axes; reconstructed images use spatial axes. Do not impose all acquisition axes on every image. An optical transfer function (OTF) is a distinct frequency-domain data kind with order/frequency axes, radial-versus-Cartesian layout, and its own sampling metadata. It cannot be passed as a spatial image merely because both came from MRC.

Harmonization combines file metadata with explicit user overrides, records old/new values and their sources, and checks the resolved layout against the actual payload. Unknown acquisition ordering or extended-header schema requires an explicit profile/override before harmonization. Inspection may report unknown fields. Overrides cannot make a truncated payload or an impossible dimension product valid. Normalize spatial units to micrometres, wavelength to nanometres, phase to radians, and frequency sampling to reciprocal micrometres when source semantics establish the conversion. Retain original values/units; unknown timestamp/dose/drift units stay unknown until a contract settles them. No background correction, rescaling, calibration estimation, or reconstruction occurs during harmonization.

Keep a few components under `src/simrecon/`: model/metadata resolution; input/output adapters (initially explicit legacy and modern MRC dialects); later numerical operations/calibration/estimation; and the thin CLI. Adapter dispatch stays private and simple. Add another adapter when a concrete source requires it; introduce no plugin registry, scheduler, generic backend framework, or native kernel in the first slice.

Modern MRC output uses a standard main header/data block plus a versioned documented extended-metadata schema in the same file. The concrete first contract proposes UTF-8 JSON inside a genuine HDF5 extended-header container, with original header/opaque extension datasets. Metadata contains data kind, logical shape/axis order, source-plane mapping, units, acquisition information, and override provenance. Use a compact factored mapping where possible, with explicit exceptions for irregular data. The exact HDF5 dataset schema, length/padding, supported dtypes and header mapping are specified in the pending MRC public contract. A project-specific tag must not be represented as officially registered. Preserve meaningful source metadata and uninterpreted extensions with their provenance rather than assigning them invented units. Unknown metadata can be preserved without being used numerically.

The broad design considered `mrcfile` for modern MRC writing/reading. The first conversion contract now proposes a small independently authored streamed modern writer and pinned `mrcfile` only as a development reader/validator reference, and h5py for the embedded metadata container; modern-input decoding and array-source output adapters remain subsequent contracts. This concrete scope choice is pending owner approval. Legacy Priism handling is a separate decoder boundary: use an applicable maintained decoder only if its semantics match the selected dialect; otherwise independently author the bounded codec from documented format behavior and independent fixtures. No IVE/Priism import, linking, executable wrapping, or copied source. Frequency-domain metadata belongs in the extended schema, not falsely labeled spatial MRC cell dimensions.

ImageJ's desired view is five-dimensional: X/Y/Z/channel/time. The owner accepts currently supported MRC behavior initially, with a better solution later. Preserve all acquisition axes in the library and the self-contained metadata, but distinguish file preservation from viewer interpretation. Bio-Formats documents base-MRC support with limited vendor-extension handling. Its inspected `develop` MRC reader gives ordinary non-RGB data one channel/one time point and skips the extended header. This is primary source evidence, not a test of the owner's installed reader. The concrete first conversion read-back now explicitly proposes initial independent-reader evidence through pinned mrcfile, with ImageJ/Bio-Formats integration deferred because no owner reader/version or working Java runtime has been established. Accepting this narrower initial boundary needs owner approval. A later ImageJ/Bio-Formats contract must pin the relevant path and establish pixels, orientation, scale, dimensions and limitations with asymmetric fixtures. Do not report a flattened stack as correct channel/time/Z interpretation. Raw SIM additionally has phase/orientation axes; displaying them in a five-dimensional viewer requires an explicit mapping or selection, never silent relabeling. [Format support](https://bio-formats.readthedocs.io/en/stable/formats/mrc.html), [reader source inspected September 30, 2026](https://github.com/ome/bioformats/blob/develop/components/formats-gpl/src/loci/formats/in/MRCReader.java).

A later OME-BigTIFF adapter or MRC reader integration can address complete ImageJ X/Y/Z/channel/time interpretation without changing the numerical core. OME-TIFF explicitly represents channel/time/Z ordering, and Bio-Formats provides a reader; this makes it a candidate, not verified performance or compatibility for this project. Large-file export and correct ImageJ interpretation need their own approved contract and evidence. No new format or ImageJ plugin is implemented or approved by this intake. [OME-TIFF specification](https://ome-model.readthedocs.io/en/stable/ome-tiff/specification.html), [Bio-Formats OME-TIFF support](https://bio-formats.readthedocs.io/en/stable/formats/ome-tiff.html).

The scale example is `2048 × 2048 × 40 × 3 × 5 × 5 × 100`, provisionally interpreted as X/Y/Z/orientation/phase/channel/time. It has `1,258,291,200,000` pixels: `2.2888 TiB` at uint16 or `4.5776 TiB` at float32 (`1 TiB = 2^40 bytes`). One channel/time-point raw acquisition at float32 is `10,066,329,600 bytes = 9.375 GiB` (`1 GiB = 2^30 bytes`); multiplying by five channels and 100 time points recovers the full size. These are storage calculations, not a measured runtime or peak-memory promise. RAM and latency targets remain unspecified.

Design inspection and conversion for selected reads and bounded block writes from the first slice. Use plane/range access with deterministic scoped file lifetimes; no whole-file materialization or full acquisition copy is required. The owner's fallback 3D processing unit is one channel/time point's complete Z acquisition across required phases/orientations. Future scientific contracts determine in-memory working sets, scratch staging, Fourier transform scope, and any valid subvolume subdivision. Chunked input/output alone does not make a whole-volume numerical transform bounded-memory. Use explicit memory/worker choices and assess selected-block peak memory; do not promise throughput without benchmarks. [NumPy memory access](https://numpy.org/doc/stable/reference/generated/numpy.memmap.html), [SciPy transform controls](https://docs.scipy.org/doc/scipy/reference/generated/scipy.fft.fftn.html).

This proposal selects responsibilities and representations for approval. Exact signatures, supported legacy variants/byte orders/modes, numerical conventions, output metadata schema, memory/error contracts, and independent fixtures must enter approved slices before executable tests or implementation. Keeping small function boundaries leaves room for a later xarray bridge, chunked store, GPU backend, or profiled native kernel; none is part of this first delivery or a promise of drop-in compatibility.

</details>
