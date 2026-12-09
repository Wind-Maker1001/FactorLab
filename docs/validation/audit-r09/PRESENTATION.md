# Public presentation boundaries

## AUD-F-005 — implemented

MCP tool results pass through the existing Console `public` conversion before constructing either text JSON or `structuredContent`. Both representations use the same converted object. Credential-named dictionary fields, split secret command arguments, inline secret arguments and credential assignments are redacted. Nonsecret arguments and client-owned reproduction paths remain available. Tracker receipts and service reproduction records remain unchanged.

No path authorization, sandbox, permission framework or execution policy is introduced.

## AUD-F-013 — implemented

The existing P6 data-quality view applies the same public conversion with local-path redaction, whether or not a manifest exists. Synthetic fixtures cover nested credential fields, Windows and POSIX absolute paths, retained numeric zero/count values, original quality bytes and the manifest checksum. The conversion does not rewrite historical evidence.

Final presentation regression in the MCP-enabled environment:

```text
python -m pytest tests/research/test_research_mcp.py tests/research/test_console.py -q -k "not stdio"
19 passed, 3 deselected in 5.13s
```

Tests exercise the actual MCP call handler and both quality-view branches. Credentials in these fixtures are synthetic. The earlier full selection stalled; the bounded baseline comparison below completes the transport follow-up.

## PR #413 — bounded stdio baseline comparison

Compared PR base `0fbbd4e8` with the follow-up working tree based on `e556aff4`, using separate built wheels and virtual environments, CPython 3.14.0, the same MCP/dependency installation, and `python -I -m pytest <test>::<name> -o pythonpath= -vv -s`. Disabling pytest's source-path injection keeps the server and parent on the installed wheel. Each test has a 60-second wall-clock limit; timeout cleanup terminates its Windows process tree.

| stdio test suffix | Base | Current |
|---|---|---|
| discovery_errors_and_no_write | TIMEOUT, 60.49 s | TIMEOUT, 60.44 s |
| tracker_pages_comparison_and_artifact_reference | PASS, 6.92 s | PASS, 6.86 s |
| data_page_and_manifest_diagnostics | PASS, 5.13 s | PASS, 4.86 s |

Both discovery logs reach the collected test without a terminal assertion result before the limit. The same timeout occurs on the PR base; this is not a passing transport test. The other two tests pass on both revisions. No transport behavior was changed for this follow-up.

The first comparison attempt failed collection because adding a shared site-packages directory did not process pywin32's initialization (`pywintypes` missing). The corrected comparison processes dependency `.pth` initialization with `site.addsitedir`, verifies wheel imports, and produces the results above. Logs and `bounded-results.json` remain under the local runtime's `audit-r09-stdio-compare` directory.
