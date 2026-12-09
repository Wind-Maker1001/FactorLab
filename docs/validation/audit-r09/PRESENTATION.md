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

Tests exercise the actual MCP call handler and both quality-view branches. Credentials in these fixtures are synthetic. An earlier full selection stalled in the existing stdio transport tests and was stopped; the focused selection excludes those three transport tests while exercising the changed output handler directly.
