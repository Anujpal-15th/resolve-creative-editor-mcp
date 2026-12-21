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

This project's own `THIRD_PARTY_NOTICES.md` and `emircbngl/davinci-resolve-mcp-free`'s CHANGELOG
independently document fixing the same class of bug (that project resolves a Windows 8.3 short path for
exactly this reason). This repo's fix is a diagnostic, not the deeper 8.3-short-path resolution — that
deeper fix is still open and needs a real non-ASCII-username Windows account to verify.

## What's tested here

`tests/test_editor_tools.py::Doctor`:
- `test_ascii_bridge_dir_is_reported_without_a_warning` — an ordinary ASCII temp folder reports
  `bridge_dir_ascii_safe: True` and no `warning` key.
- `test_non_ascii_bridge_dir_is_flagged` — a folder path containing `café` reports
  `bridge_dir_ascii_safe: False` and a `warning` naming `RESOLVE_BRIDGE_DIR`.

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

Nothing here has been run against a real DaVinci Resolve instance. `tests/live_resolve.py` — the only
check that touches actual Resolve — has not been run by anyone yet for the current state of `main`
(post-PR #4) or for this branch. The 8.3-short-path fix itself (as opposed to this diagnostic) is not
implemented; see this repo's `PATCH_NOTES.md` and `THIRD_PARTY_NOTICES.md` for the broader context this
grew out of.
