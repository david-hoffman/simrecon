# Review and remediation of SIMrecon main

## Current state

The owner asked for a full review of the new main, closure of completed issues,
a roadmap and execution. The first review covered `64a752b`. The implementation
base is `638a40854b0c5fee46abc9dd2eadd2c65b59a1a4`, tree
`317e67272dc4145b0bbb8ea5dca84fa9f7a8b111`. Work is local on
`fix/review-findings`. No release, merge or publication is part of this task.
No execution or cost limits were specified.

## Reconciliation with main

For each row the coordinator checked the issue, the delivered files, the
merged PR's review and verification evidence, and the successful Ubuntu 24.04
job. GitHub confirmed all eight closures as completed.

| Issue | Delivered by | Scope of completion | Verification run |
| --- | --- | --- | --- |
| #112 | #121, 8053c45 | Mixed-precision study, acceptance method and staged proposal | 43653094741 |
| #115 | #122, e2f9f37 | Wide allocation representation and retained dimension/index checks | 43658204041 |
| #116 | #123, e596c31 | Working-set measurements and ranked follow-ups through the demonstrated sizes | 43815921420 |
| #117 | #124, 1c8a1d9 | Compact refinement lifetime and matched measurements | 43853442041 |
| #119 | #126, e8a03db | Prepared-band ownership design, release points and implementation plan | 43922720381 |
| #120 | #127, 445e17f | Explicitly permitted negative result. Output bytes changed, so resource qualification stopped | 43961739652 |
| #113 | #128, a08e11f | Opt-in known-parameter single precision with independent inputs and tests | 44018646963 |
| #114 | #129, 638a408 | Half-precision feasibility study with no activation recommended | 44155096569 |

Issue #118 was already closed with #125. Issue #85 remains open for a separate
automatic Wiener selection feature. None of the above establishes full-volume
feasibility or a 16 GiB guarantee. The scalar and storage defects found in
review of the new code are included below.

## Roadmap and acceptance

1. **Reproduce the scientific failures before touching the implementation.**
   Use the existing CE02–CE07, single-known, wide-allocation and MRC contracts.
   Preserve supported positive cases, diagnostics, signed images, raw Nyquist
   conventions, error domains and caller ownership. Test public operations with
   independent examples. Do not replace a zero test with a magnitude cutoff.
2. **Protect quantitative output.** Acquisition owns preparation, modes and
   drift. Preserve additive frame sums separately from sine weighting, cancel
   common uniform phase content, respect zero outside-support noise and resolve
   weak high-pass weights and widely spaced cubic samples. Optics owns bead
   centering, sign and projected zeros. Estimation and reconstruction own equal
   overlap energy, positive Wiener endpoints and known-filter error context.
3. **Check inputs before conversion.** Validate backing data, temporal and
   extended scalar kinds, exact zoom and opt-in single profile, binary16
   transfer and bead values, interpolation precision and resolvable public
   annotations. Reuse validated transfer data within one call. Release spent
   inverse-transform views. IO owns literal header/plane ranges, decimal
   channel identity, and representable MRC cell sampling.
4. **Make verification reliable.** Bound changes to readiness and Java lookup,
   inherited test options, fresh and well-formed report and wheel evidence,
   Java identity minimization, source-free pytest and the development-only
   filelock lock entry. Preserve full checks, valid failures and ordinary
   focused test selection. The coordinator owns the lock and guidance on
   two-layer Git recovery and current reconstruction interfaces.
5. **Verify the exact committed candidate.** Require focused checks, the
   unmodified full gate command `make verify PYTHON=.venv/bin/python` and
   fresh independent review. Local Debian evidence is distinct from Ubuntu
   CI. Final identities, checks, failures, coverage and review results go in
   the delivery handoff outside tracked bytes.

## Execution record

High-risk scientific and binary work uses fresh blind A/B, implementation C
and fresh post-gate D. Bounded tool changes get a separate independent review.
The coordinator uses CLOUD107 fresh sessions without inherited history, per
the [accepted route](single-known-reconstruction.md). Access restrictions are
prompt based. Model serving details, effort, response and token counts,
cache, cost, total elapsed and owner wait are unknown. Attempts and corrections
remain cumulative. Coverage follows PROJECT's approved behavior and independent
risk review with advisory native percentages and all installed checks intact.

- One nonblind review of the new precision and allocation changes supplemented
  the original review. The 8 MiB full transfer on a 4 by 8 by 8 volume needed
  652 validations for 651 queries on main. The public probe uses
  `c_known_fixture.bands_from`, float32 arange reshaped to (1,1,3,4,8,8),
  unit (2,16,128,128) full samples, increments 0.25 and 0.5, and `known` defaults.
- The coordinator updated only filelock 4.2.1 to 4.5.1. Lock SHA-256
  `aef54dc6d37b3427ea52ff1514eb07d866c62538b238d3c285be69b445400f5d`.
  The online locked audit found no advisories in 29 packages. Earlier evidence
  on the original lock failed with 30 advisories. Local recovery round trip
  passed for staged B, original and working A, and an untracked file.
- Two bounded workers covered verification/readiness (0fc3aa5, nine failing
  cases before repair, 307 focused passes including PATH-only Java) and
  diagnostic handling (b4d895b, eleven initial failures, 118 focused passes).
  Full verification rejects any nonblank PYTEST_ADDOPTS. Ordinary pytest
  retains it. Report freshness uses observed file identity, size and
  nanosecond mtime at production and collection. This cannot authenticate a
  producer. Source-free diagnostics depend on the pinned pytest rewrite hook.
- Numerical A authored 23 cases and added a positive CE07 Nyquist case after
  blind B1 review. Fresh B2 accepted 24 cases at 0d3c64a, SHA-256
  `dde90aeae833a5335a1edfd46c35f7fb7873dbb6be8411ef103a6fd190d25e70`.
  Baseline source-free result was 14 failures and 10 passes. D must assess
  the numerical basis of any rejected fit. Boundary A wrote 31 cases and
  addressed three typing errors and B1's axial and modulation gaps. Fresh B2
  retained 28 of 34 cases and requested that six diagnostics also allow
  an informative profile validation stage. No fixture or tolerance changed.
- Focused Pyright initially missed installed packages under the sandbox.
  Targeted checks used the selected interpreter with the dependencies visible.
  Readiness and preflight passed in a separate local clone with the same two
  pinned reader jars. The original checkout's previous reports stay in place.
- Boundary B3 narrowed the remaining issue to punctuation in numeric stage
  messages. B4 accepted the correction at 4d2e1b4, SHA-256
  `cc17409679925b06a3bb9a6595b68f47fa4d579e0529441211a38fe42ddb4d27`.
  The two blind authors had one and three review-driven corrections,
  respectively. Six fresh B reviews total. No reported implementation exposure.
  The resulting frozen tests tree is `07e48c0f15dc5dd83e83fcbf8ccd98a155c1a9d9`.
  The contracts tree is `96a504d6a23d0dcec2f8cca27fba495999c79e69`.
  Together, 48 failures, ten passes and one warning on the main product
  tree became 58 passes with two dependency deprecations in local integration.
- Six independent C assignments covered acquisition preparation and drift,
  optical transfer, estimation and double reconstruction, single reconstruction,
  scalar and workflow declarations, and file conversion. A transient reference
  to a removed estimation variable failed integration and was repaired before
  the passing focused rerun. The coordinator removed the disposable recovery
  repositories and sampled file fixtures. The test clone is temporary. The
  delivery evidence is retained outside the repository.
- The four IO regressions and existing MRC suites passed (52 cases) along
  with eight composition checks. Optics passed 363 selected cases. Single
  precision passed 304, and scalar handling passed 738 existing cases. These
  selections overlap other runs and have no additive coverage interpretation.
  The 349-case integration pass included both regression files, workflow
  failures, module migration, lifetimes and summary reconstruction. Later
  refinements to the off-frame sum and final decreasing Wiener step require
  the complete run on the committed bytes.
- The original three public probes now reject both zero-divisor frames,
  give the same positive 0.2177705493 bead side sample at either center, and
  reject absent higher energy with and without an amplitude floor. For the
  transfer comparison, initial preparation now uses a different arithmetic
  order. Holding the prepared quadratures fixed instead (default_rng(0),
  real then imaginary integers from -8 through 8, divided by 16) reduced
  validations from 652 to one with 651 stencil evaluations and identical
  image bytes. Weak references also showed the previous complex64 inverse
  owner released before the next transform. Neither observation establishes
  peak memory or latency for a full volume. The final handoff records the
  gate and independent reviews against the exact committed tree.

### Post-gate corrections

Candidate `dab7c4a` passed all 13 local phases with 3,872 tests and 49
warnings. Receipt SHA-256
`494bf6eadc5ee0aa084948aa73702af9cf664088c7f1cdf81cacc5fb5cbbbfb9`.
Its first aggregate D review and bounded review found additional cases
requiring correction. The specialist accepted the file and declaration work
with a caveat on direct optical bounds. The coordinator confirmed those bounds
apply to the original caller values under CE04 K24 and CE05 E27. These
findings supersede readiness of the first candidate.

- Two supplemental A continuations and two fresh B reviews retained the
  earlier cases and added 11 numerical and four direct input cases. Seven and
  four respectively reproduced failures. Accepted files at `ed5f46f` and
  `0958c93` have SHA-256 `d918a2d90f55583cecc351e252a9f9db56b970843797e3048cd072a67bd8a833`
  and `aef6721699dc13594d7279b90e004f29901fb19f7b6b0ac91264c555a9e7f15a`.
  The complete revised tests tree is `aceea15f31c27dcbb14e7e51391d82b66fafce13`.
- Four C continuations cover cancellation in weighted sums, widely spaced
  overdetermined cubic fits including duplicates, rescaled bead sign samples,
  weighted complex equal energy and the original real optical limits.
  No new feature or scientific tolerance is selected.
- Two bounded continuations corrected corrupt compressed wheel evidence,
  empty coverage HTML, duplicate JSON keys, optimized source-free pytest,
  and blank Java property parsing. Focused suites passed 204 and 122 cases.
  The earlier candidate, rejected reviews and all repair rounds remain in
  the cumulative record. The independent final verdicts and exact local
  results belong to the external handoff after the new full run.
- Local 256 by 256 reduction probes showed approximately 0.8–1.1 ms
  for positive camera planes and 21–25 ms for signed planes with nonzero
  offsets after residual compensation. The latter is a cost of protecting
  the sign of small sums. Higher-precision bead sign reevaluation can also
  be expensive on dense cancelling samples. Exact three-column drift fits
  use rational arithmetic on the binary64 inputs. Transfer weighting uses
  bounded integer power differences. These choices do not imply exact
  real arithmetic for the rest of the pipeline.

### Second independent review and corrective scope

The second candidate `c1208f4` passed 13 local phases on Debian with 3,897
tests and 49 warnings. Receipt SHA-256
`1205c5b4f08c5c7626a880e7b5cda17440109e21b0181d7c8f075ab7ea2fa70f`.
The bounded review accepted the tooling. Independent scientific review
found further decision failures. The new acceptance checks cover these
cases and retain the prior positive and negative controls.

- The same two blind authors added 13 numerical and six boundary cases.
  Fresh B accepted the six, SHA-256
  `40d967476134fcc3e7a965e436763fdba97031437ba51e2103dcfdd6ee356d77`.
  The first numerical review accepted 11 decisions but identified two
  precision assertions that went beyond the standalone sampling contract.
  The author bounded the direct value error by four binary64 roundoffs at
  scale three. A fresh reviewer accepted the change, SHA-256
  `c82d38c3adfe5cdc687558dd161fdc554377eb49f08079a4c66a81df5a0be3f6`.
  The revised tests gave 17 failures and 75 passes on the second candidate.
  The required invalid-address and singularity rejections remain exact.
- The coordinator also reproduced three cases of invalid original real
  declarations at the square bead entry. Boundary A and a fresh B extended
  the original limits to cover those three failures under CE03. Accepted
  file SHA-256
  `d6639bdce5f1d39ca944dc5b805e7167f63508ff6d88643341ea1d53064da08a`.
  All 95 numerical and boundary checks passed after correction. Frozen
  tests tree `c86bcc32ea8c39d8ed94b8c35a7dbd8479f7adb6`. The cumulative
  blind review count is twelve, including four in this round.
- Four continuing implementation owners covered camera and Fourier sums,
  bead signs, constant interpolation and scalar validation. Mirrored sine
  weights preserve signed sums, small slopes survive power-of-two scaling,
  and exact spatial repeats constrain the available Fourier bins. At an
  integer-centered uncompensated sign ambiguity, the phase images are kept
  to resolve complete cycles before rounding trigonometric terms. Higher
  work and memory on this path remain a limit. In both transfer layouts,
  every address is validated before taking a constant on the active face.
  The direct inputs are checked at their original precision.
- A local Ubuntu 24.04 container is available for the last gate. The trusted
  host certificate bundle resolved the first container preflight's package
  certificate error. The run uses an isolated checkout and home plus the
  read-only pinned toolchain. CI remains a separate observation. The external
  handoff owns the final candidate, cost measurements and independent verdicts.
- A six-plane 256 by 256 public timing probe found a roughly sixteenfold
  cost for signed frames with varying slopes. The acquisition owner added
  a faster exact product calculation after checking the subtraction, count
  precision and exponent bounds. Splitting a 53-bit weight into 27 and 26
  bits makes each product with a 24-bit count exactly representable before
  summation. The other signed cases keep the slower residual calculation.
  The same 95 focused cases passed again. This is a local synthetic timing
  comparison, with no throughput guarantee for whole acquisitions.

### Additional sign and noise checks

The Ubuntu 24.04.5 local container verified `e55a389` in all 13 phases,
3,919 tests with 49 warnings. Receipt SHA-256
`6eaadb42f8949e4af41f052cfe7c94ba2b95e8c1e356be6094862f2991c4b7a2`.
The third bounded review accepted the unchanged tool and gate scope. The
third scientific review confirmed the signed product split on 960
independent frames and retained the existing test evidence. It also found
three cases where the symmetry checks were incomplete. The prior pass
belongs only to that snapshot.

- Unequal sine weights can still cancel exactly across three rows. Additive
  horizontal and vertical stripes can repeat on both axes and have no power
  on the diagonals. A bead lattice's exact zero can persist through a
  fractional shift or a nonzero sphere divisor at every frequency in the
  sign bin. A spatially uniform offset affects only lateral zero frequency.
- Numerical A appended 18 examples and a thirteenth blind B accepted
  SHA-256 `7fb2562282ed96a073fae9f74b066b962fecaccd3cad313f6deca4920c0a63db`.
  The two files now contain 113 cases. Twelve failed on the previous product
  and 101 passed. The positive controls include oppositely signed changes to
  individual detector counts and a ring whose aggregate cancellation must
  disappear after applying unequal sphere responses. The tests tree at
  `9dc695c` is `f545a10a4721da36f680a79b243dfb44deed2cc8`.
- The separate CE07 observation concerns non-built-in rational values in
  calibration mappings. Section 2 specifies built-in settings and explicitly
  named NumPy values. This task leaves acceptance of other mapping types
  unspecified. The direct CE03 limits have their own original-value checks.
- Two continuing C assignments made the corrections. The shared cycle
  reducer now applies to signed sine-window products as well as bead phases.
  Additive planes have no mixed Fourier frequencies, with a check for exact
  row and column differences before common scaling. Ambiguous bead signs
  replay validated input planes without retaining another volume. The
  represented center enters the phase period, and different sphere divisors
  retain separate contributions. This supersedes the earlier integral-center
  and uncompensated limits. The 113 focused cases passed. Cost can grow for
  dense cancelling frames, multiple sine-window off exposures and large
  groups of frequencies. Earlier edge and camera operations and the final
  sum across different compensation weights still use finite precision.

### Calibration invariance

Candidate `453c6f0` passed 13 phases locally on Ubuntu 24.04.5 with 3,937
tests and 49 warnings. Receipt SHA-256
`b67f5a539ef6318ba4dc283fb2fb48427ce4e8baa4aaf242ef69c386e890538b`.
The fourth bounded review accepted the unchanged tools. Independent D4
retained the prior scientific checks, including 96 additional sine-window
probes. It found two remaining changes in results when varying the calibration
of a detector with no net counts. Those findings supersede the candidate.

- A slope of 1.1 on all active bead pixels gave opposite sign decisions
  depending on the slope of an unused pixel. In the periodic on/off case,
  changing a slope at a pixel with raw equal to background let zero outside
  power pass. The correction must retain the influence of actual signal
  and leave supported noise and angle decisions unchanged at inactive sites.
- The numerical author added four cases. A fourteenth independent blind B
  accepted the 70-case file at SHA-256
  `f4ed61b9f14c727cf4561aa52cbe5a24a2fc6a04edadff5ace6bb4aa12aea648`.
  Two failures and two passing controls join 113 retained passes in the
  pre-repair run. Frozen tests tree `68a1120efdc0408605a99908275f734682ab027a`.
  The same optical and acquisition owners are responsible for preserving
  the calibrated products in their respective decisions.
