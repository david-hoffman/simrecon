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
