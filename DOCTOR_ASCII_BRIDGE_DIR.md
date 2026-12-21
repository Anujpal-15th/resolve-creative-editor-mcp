# Bridge folder ASCII diagnostic — test coverage

## What this adds

`editor_tools.doctor()` already reports `bridge_dir_ascii_safe` and a warning when the bridge folder path
(`mcp_server.DIR`) contains non-ASCII characters (merged into `main` in PR #4, commit `055e0ce`). That
code had no dedicated test. This branch adds one, in `tests/test_editor_tools.py`'s new `Doctor` class,
and tidies a comment that referenced an external audit file not tracked in this repo.

## Why it matters

Resolve's embedded Lua reads `os.getenv("USERPROFILE")` to build the bridge folder path
(`resolve_bridge.lua`); Python reads the same folder via `os.path.expanduser("~")`
(`mcp_server.py`). Lua's C-level `getenv` on Windows is not guaranteed to decode a non-ASCII profile name
(accented, Cyrillic, CJK, etc.) the same way Python does, so the two sides can compute different byte
sequences for "the same" folder. The practical symptom is the bridge silently never connecting — no
error, just a permanent "Bridge not running" that looks identical to the bridge genuinely not being
started. `doctor()`'s `bridge_dir_ascii_safe` field exists to surface that specific cause instead of
leaving the user to guess, by pointing at the already-supported `RESOLVE_BRIDGE_DIR` / `BRIDGE_DIR`
override.

## How to work around it

1. Make a folder with only plain English characters in its path, such as `C:\rce`, and copy `resolve_bridge.lua` there.
2. Set the environment variable `RESOLVE_BRIDGE_DIR` to `C:\rce` for your MCP client, then restart the client.
3. In Resolve's Console (Lua tab), run this instead of the line in README step 3, which uses the folder that fails:

   ```lua
   BRIDGE_DIR = "C:\\rce\\"; dofile(BRIDGE_DIR .. "resolve_bridge.lua")
   ```

`BRIDGE_DIR` **must end with a backslash** (written `\\` in Lua). The bridge joins file names straight onto it, so
without one it looks for `C:\rcerequest.lua` and never connects.

That line is for Resolve 21.1 and older. On 21.2 and newer, `dofile` is gone, and it hasn't been checked whether a
script started with `fusion:RunScript` can see `BRIDGE_DIR`.

## Related work

The CHANGELOG of `emircbngl/davinci-resolve-mcp-free` describes fixing the same class of bug by resolving a
Windows 8.3 short path. This repo's fix is a diagnostic, not the deeper 8.3-short-path resolution — that
deeper fix is still open and needs a real non-ASCII-username Windows account to verify.

## What's tested here

`tests/test_editor_tools.py::Doctor`:
- `test_ascii_bridge_dir_is_reported_without_a_warning` — an ordinary ASCII temp folder reports
  `bridge_dir_ascii_safe: True` and no `warning` key.
- `test_non_ascii_bridge_dir_is_flagged` — a folder path containing `café` reports
  `bridge_dir_ascii_safe: False` and a `warning` naming `RESOLVE_BRIDGE_DIR` and the closing backslash.

Both monkeypatch `mcp_server.DIR` directly (the same pattern `Base.use()` already uses for
`mcp_server.call_bridge` elsewhere in this file) — no Resolve, network, or live bridge involved. Run them
with:

```
python -m unittest tests.test_editor_tools.Doctor -v
```

or as part of the full suite:

```
python -m unittest discover -s tests -v
```

Result on this machine, full suite, 2026-12-22: 101/101 passed (including these two), lupa and FFmpeg both
present so the Lua-bridge integration tests and real-FFmpeg tests ran rather than skipping.

## What's still not verified

This diagnostic and the workaround above have not been tried with a real non-ASCII Windows username or in real
Resolve. For the connector as a whole, `tests/live_resolve.py` passed 23 of 23 on Resolve 21.1.0.17 free on
2026-12-22, on commit `e34c439`, but it doesn't cover this diagnostic. `PATCH_NOTES.md` lists what was and wasn't
checked live. The 8.3-short-path fix itself (as opposed to this diagnostic) is not implemented.
