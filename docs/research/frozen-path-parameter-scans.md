# Frozen-path parameter scans

`factorlab-research` accepts `entry: "grid_scan"` for static-grid candidates evaluated on the same frozen historical or Monte Carlo paths. It uses the parameter study's existing execution, path reductions, passive controls and paired statistics. It does not select a utility optimum or confer financial admission.

## Inputs and outputs

The task requires two portable relative input paths:

- `definition`: JSON containing `configurations`, the same candidate-ID → economic definition mapping written by the parameter study's `definition.json`. A `baseline` candidate is required. Existing stage definitions can be supplied without rewriting their historical metadata.
- `data`: float64 NPY matrix of shape `(paths, observations)`, including the initial observation at column zero. Quotes must already be positive, finite and frozen to six decimals. Each row is one independent replay; rows are not joined into a continuous account.

Candidate definitions retain grid settings, Decimal rules, initial capital, fee rate, slippage and capacity. Candidates share supplied prices, not regenerated random paths. `batch_size` is the only task parameter (default 256). This trace-and-control adapter is CPU-only; existing MC and static-grid accelerator entries remain available separately.

For every candidate, the task writes its pathwise metric array and matched `-hold` / `-endowed` arrays, plus `cash.npy`. `report.json` includes unconditional summaries, paired differences against baseline and controls, the input definition and the existing `METRICS` order. It does not discard zero-fill paths, force terminal liquidation, or omit the initial observation from trace averages. Candidate/control artifact IDs must not collide.

## Example

`configs/research/grid_scan_example.json` defines geometric and arithmetic candidates. `grid_scan_batch_example.json` combines historical replay, seeded MC and parameter scan tasks. Its zero commit is a template: replace it with the full commit of the built research wheel. Copy both JSON files to a fresh input directory and add `history.npy` and `mc-paths.npy` there.

For a small execution example, not historical financial evidence:

```python
import json
from pathlib import Path
import numpy as np
from factorlab.experiments.grid_batch import batches, configuration

root = Path("inputs")
np.save(root / "history.npy", np.array([
    [204.34, 180., 190., 180., 200.],
    [204.34, 210., 200., 220., 180.],
    [204.34, 205., 206., 207., 208.],
], dtype=np.float64))
definition, _ = configuration("configs/mc05_grid_tail.json")
definition["experiment"]["steps"] = 12
prices = np.concatenate([p for _, p in batches(definition, 5, 2, 1729)])
np.save(root / "mc-paths.npy", prices)
manifest = json.loads((root / "grid_scan_batch_example.json").read_text())
manifest["commit"] = "<full research-wheel commit>"
(root / "manifest.json").write_text(json.dumps(manifest))
```

Use the installed, commit-pinned research wheel as described in [MC-COLAB-03](colab.md):

```sh
factorlab-research validate --manifest inputs/manifest.json
factorlab-research plan --manifest inputs/manifest.json
factorlab-research local --manifest inputs/manifest.json --output scan-results
```

`dispatch` is the same existing entry when combining supported CPU/GPU/Colab tasks. A frozen-path scan must not be explicitly placed on an accelerator. Input staging, isolated workers, resource budgets, declared outputs and result bundling retain their normal batch semantics.

For historical studies, keep the original data identity, as-of/availability facts and calibration/validation boundaries in the definition. A price array alone is not proof of causal availability. For MC studies, keep model, seed, batch/chunk and path identity: changing any of these can change the random stream even with the same seed. Generate a frozen matrix once before comparing candidates.


## Financial result

The frozen MC-GRID-OPT-01 cross-model, multiplicity-corrected rule admitted zero research-profitability candidates; [financial evidence](monte-carlo-financial-evidence.md) preserves its counts, negative outcomes and reproduction configuration.


## Source and recovery

Source snapshot `433cd82`; original repository paths: `docs/research/frozen-path-parameter-scans.md`. Original study statuses describe their frozen evidence, not blanket restrictions on later studies. Recover original Markdown and locate original study payloads through [history recovery](../validation/history/README.md) and [INDEX.csv](../validation/history/P13-04-INDEX.csv), filtering by original path; Git originals remain available with `git show 433cd82:<original-path>`. New study outputs belong under `results/`.
