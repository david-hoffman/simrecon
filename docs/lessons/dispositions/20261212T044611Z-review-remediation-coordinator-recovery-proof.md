# Verification of the two-layer recovery example

**Version 1.0**

- Record kind: disposition
- ID: 20261212T044611Z-review-remediation-coordinator-recovery-proof
- Date: 2026-12-12T04:46:11Z
- Task / deciding role: [Review remediation](../../tasks/review-remediation.md), coordinator
- Lesson IDs: 20261212T044611Z-review-remediation-coordinator-staged-recovery
- Finding IDs / scope: review-remediation-F001, preserving differing staged and on-disk contents of ordinary tracked files in recovery instructions
- State: resolved
- Completion conditions: Recover the staged and working versions independently, including the case when HEAD and disk match. Retain named untracked files separately.
- Basis / evidence: 92558b9 documents the tested two-patch procedure. In a fresh local clone both regenerated diffs and the named untracked file compared byte-for-byte equal to the originals. Conflicted indexes and submodules were outside this example.
- Work links: [Recovery guide](../../operations/task-recovery.md) and 92558b9
- Relationships: none
- Revisit: If the recovery procedure or type of saved work changes, rerun the round trip for the new scope.
