# Bridge never connects: accents or other letters in the Windows user name

`edit__doctor` reports `bridge_dir_ascii_safe: false` and a warning when the bridge folder's path contains anything but plain
English characters. This page explains the warning and the way around it.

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

## Not verified

Neither the warning nor the workaround has been tried with a real non-English Windows user name. A deeper fix, using the folder's
Windows 8.3 short path as `emircbngl/davinci-resolve-mcp-free` describes, is not implemented. The warning itself is covered by
`tests/test_editor_tools.py::Doctor`.
