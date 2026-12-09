# Native publication deduplication

The covariance, Grid CPU and Tier-2 adapters share the existing immutable publication operation through `factorlab.compute.native_publication.publish_native`. R07 A029's complete private build and first-writer hard-link publication remain the contract: only `FileExistsError` from a competing publication is ignored. Compiler and filesystem failures propagate; existing corrupt libraries fail at loading rather than being replaced.

Cache namespaces, source/platform/machine/compiler version keys, compiler commands and floating-point flags, library names and ctypes signatures remain unchanged. The helper owns only parent creation, existing-entry reuse, temporary build lifetime and hard-link publication. It introduces no locking or replacement.

Added tests synchronize two spawned adapter processes after their private outputs exist. All three adapters exercise competing successful publications, failed builds and publication of invalid library bytes followed by real loader failures in both processes. Separate existing-corrupt-cache tests verify refusal to rebuild or overwrite; publication permission errors propagate and remove private output.

Validation completed with Python 3.14.0, NumPy 2.3.5, pytest 8.4.2 and ziglang 0.15.2:

```text
D:/Code/FactorLab-worktrees/_runtimes/audit-r07-tests/Scripts/python.exe -m pytest tests/research/test_native_publication.py tests/research/test_grid_batch_simulation.py tests/research/test_tier2_indicators.py tests/research/test_stable_covariance.py -q
102 passed in 57.18s
```

This includes the original synchronized real-compiler Grid cold-publication race, Grid stepwise Paper/native parity, Tier-2 array/account trace parity and covariance decimal-reference/extreme-value regression cases.