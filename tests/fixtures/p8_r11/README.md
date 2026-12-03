# Frozen lifecycle publication regression inputs

Source: `docs/validation/p8-r11/` at repository commit `433cd82900689424b43b44fca2cd8dc4dcdc123a`. The complete original publication is recoverable through [the historical archive](../../../docs/validation/history/README.md).

`summary.json.gz` contains the complete published S02 handoff and all 36 expanded Monte Carlo scenario records. `s02_handoff.json.gz` contains the independently published complete handoff contract. Each file decompresses to the exact bytes of its previous regression fixture.

Both CSVs retain every original row and only the columns consumed by `test_p8_r11_review_remediation.py`. The expanded-scenario table preserves missing paired deltas, path counts and comparison status; the ablation table preserves mechanism/reoptimized classifications and unrounded statistical inputs. These fixtures test the publication contract, not a new financial experiment or a rerun of the original study.

To run the same assertions against the complete restored publication:

```sh
FACTORLAB_P8_R11_EVIDENCE=/path/to/restored/docs/validation/p8-r11 \
  python -m pytest tests/research/test_p8_r11_review_remediation.py
```
