# Reproduction

Use a fresh isolated environment and explicit existing Agent executable. No
production VM, cloud deployment or CI activation is involved.

```sh
python tools/research/build_research_wheel.py --commit FULL_COMMIT --output NEW_WHEEL_DIRECTORY
python -m pip install 'factorlab[research-mcp] @ file:///ABSOLUTE_WHEEL'
python -m pip install numpy pandas scipy scikit-learn pyarrow PyYAML psutil packaging pytest
python -m pytest tests/research/test_research_mcp.py tests/research/test_research_service.py tests/research/test_research_data_discovery.py tests/research/test_tracker_discovery.py tests/research/test_research_discovery.py tests/research/test_research_batch.py -q
```

Choose dependency versions within the project's existing bounds. For clean
installation acceptance, install the wheel rather than relying on source imports.

## Real Agent comparison

`measure_research_agent.py` invokes an existing CC executable and records its
native stream-json. It does not simulate tool choices or implement an Agent loop.
Select the same installed client, served model and effort for both runs. The
fixture is the existing deterministic P22-06 cross-strategy synthetic study with
a necessary comparator replication; its qualification stays synthetic.

```sh
python tools/research/measure_research_agent.py prepare --root NEW_PRIVATE_EVIDENCE --python INSTALLED_PYTHON --commit FULL_COMMIT
python tools/research/measure_research_agent.py run --root PRIVATE_EVIDENCE --python INSTALLED_PYTHON --client EXISTING_CC --model SAME_MODEL --arm cli
python tools/research/measure_research_agent.py run --root PRIVATE_EVIDENCE --python INSTALLED_PYTHON --client EXISTING_CC --model SAME_MODEL --arm mcp
python tools/research/measure_research_mcp.py --python INSTALLED_PYTHON --output RESOURCE_JSON
```

A read-only discovery probe can be invoked with `run --probe --arm mcp` and the
same root/python/client/model arguments. Its cap is 180 seconds; it writes
`probe.jsonl`, `probe.stderr`, and `probe-measurement.json`, separate from full
workflow files. The recorded e665ee30 probe timed out; these commands are
reproduction instructions, not a recommendation to continue paid retries.

Do not publish raw native transcripts without export review: they can contain
machine paths, inherited client context or configuration. Published measurement
summaries exclude those contents. Tool-call bytes are serialized UTF-8 argument
and result payloads; transcript bytes, tool schemas and protocol bytes are separate
observations. Native-reported usage is not an independently verified bill.
Unavailable token evidence is `UNKNOWN`.

A fresh pair creates new real research outputs; it does not reuse the other arm's
answers. Inspect batch `state.json`, the two `study.json` files and readonly Tracker
comparison/reproduction results. Normalize only timestamps, run/output paths and
other explicitly nondeterministic identities; never normalize financial metrics,
qualification, source identity or resource limits.
