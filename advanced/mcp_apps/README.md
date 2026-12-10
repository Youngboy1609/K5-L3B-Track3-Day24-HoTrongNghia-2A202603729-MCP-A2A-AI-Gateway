# MCP Apps case review

This bonus adds a separate `case-review` MCP server. It reads generated files from
`outputs/` and `traces/`, shows the result in a sandboxed HTML view, and appends
human flags to `review/flags.jsonl`. It never calls the Evidence Gateway or edits
the submitted output files.

Run from the repository root after the normal `day24 run`:

```powershell
python -m advanced.mcp_apps.serve
```

For the protocol test, run the in-process test from the project environment:

```powershell
python -m pytest advanced/mcp_apps/test_server.py -q
```

For the visual demo, use the official `ext-apps/examples/basic-host` host, point
`SERVERS` at this server, open three cases, and flag one with `HUMAN_REVIEW`.
Record the host screenshot or GIF in the individual report only after using real
generated outputs.
