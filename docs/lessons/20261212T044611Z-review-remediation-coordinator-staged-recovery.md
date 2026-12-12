# Staged changes can disappear from a comparison with HEAD

**Version 1.0**

- ID: 20261212T044611Z-review-remediation-coordinator-staged-recovery
- Date: 2026-12-12T04:46:11Z
- Task: [Review remediation](../tasks/review-remediation.md)
- Role: coordinator
- Topic: checkpoint recovery
- Status: confirmed
- Observation: A binary file with bytes A NUL at HEAD, B NUL staged and A NUL on disk produced a zero-byte patch against HEAD. The staged version existed only in the index.
- Evidence: On Debian 13, reproduce with an isolated Git repository, stage the B version and write A again. Compare  with the two diffs in [task recovery](../operations/task-recovery.md) at 92558b9. The latter restored distinct versions and identical patch bytes in a clean clone.
- Suggested action: Preserve separate staged and unstaged patches and verify the restoration before retiring the original.
