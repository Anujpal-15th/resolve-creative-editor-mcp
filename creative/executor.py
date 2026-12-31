"""The one door to the timeline. Every tool that changes something in Resolve goes through door(), from any MCP client:

- one change at a time across all sessions (an operating system lock, freed even if the holder is killed);
- a journal. A change that began and never ended is found by the next one and marked unknown, never repeated on its own;
- the floor: while a studio production works on a timeline, changes from anywhere else are refused."""
import contextlib
import os
import re
import sqlite3
import sys
import time
import uuid

import mcp_server as M

from . import store

KEEP = 300  # finished journal entries
WAIT = 20  # seconds for another session's change to end
# Bridge operations that leave the edit as it is. Anything not listed counts as a change.
HARMLESS = {"get_state", "list_projects", "list_timelines", "list_media", "list_timeline_items", "list_markers", "item_details", "audio_modes",
            "grade_info", "fx_info", "capabilities", "probe_color", "probe_api", "export_frame", "review_item", "list_render_presets", "render_status",
            "goto_timecode", "open_page", "duplicate_timeline", "set_current_timeline", "refresh_luts", "export_timeline", "reload_bridge"}
# legacy__ tools that change the open timeline, so they need the floor.
ON_TIMELINE = {"append_clips", "add_track", "set_grade", "set_lut", "set_item_properties", "delete_items", "add_text_plus", "style_text_plus",
               "add_marker", "delete_marker"}
READING = re.compile(r"^(get|list|is|has|probe|inspect|read|find|search|describe|export|runtime|status|help|check|analy[sz]e)(_|$)")

_inside, _acting = [], []


class Refused(ValueError):
    """Nothing was changed."""


def _changes(op, args):
    return any(_changes(c["op"], c.get("args") or {}) for c in args["calls"]) if op == "batch" else op not in HARMLESS


def note(op, args):
    """Called before a bridge operation is sent, so a half-done change can be told from one that never began."""
    if _inside and _changes(op, args):
        _inside[-1]["sent"] += 1


def never_ran(op, args):
    if _inside and _changes(op, args):
        _inside[-1]["sent"] -= 1


def _end(entry, status, reason=""):
    def edit(docs):
        # Newest first is not known here, so sort by time; unknown entries stay until somebody settles them.
        old = sorted((d for d in docs.values() if d["status"] not in ("started", "unknown")), key=lambda d: d["at"])[:-KEEP]
        return [{**{k: v for k, v in entry.items() if k != "sent"}, "status": status, "reason": str(reason)[:300], "ended": time.time()}], [d["id"] for d in old], None
    try:
        store.change("write", edit)
    except sqlite3.Error as exc:  # the change itself is over: an error here would invite doing it again. The entry stays open, so the next change reports it.
        sys.stderr.write(f"the journal could not be closed for {entry['tool']}: {exc}\n")


def _begin(tool, where, by):
    entry = {"id": "W" + uuid.uuid4().hex[:10], "tool": tool, "where": where, "by": by, "at": time.time(), "status": "started"}

    def edit(docs):  # we hold the lock, so whoever left these is gone
        lost = [{**d, "status": "unknown", "reason": "the program stopped before this change was finished"} for d in docs.values() if d["status"] == "started"]
        return [*lost, entry], [], None
    try:
        store.change("write", edit)
    except sqlite3.Error as exc:
        raise Refused(f"nothing was changed: the journal in {store.path()} can't be written ({exc}). If it stays like this, close all assistants and rename that file; "
                      "lessons and projects in it are then no longer found") from exc
    return {**entry, "sent": 0}


def floor(where):
    return store.get("floor", where) if where else None


def floors():
    return store.every("floor")


def take_floor(where, production, name):
    def edit(docs):
        held = docs.get(where)
        if held and held["production"] != production:
            raise Refused(f"the production {held['name']!r} ({held['production']}) is working on {where}; pause or finish it first")
        return [{"id": where, "production": production, "name": name}], [], None
    store.change("floor", edit)


def leave_floor(production):
    return store.change("floor", lambda docs: ([], [k for k, d in docs.items() if d["production"] == production], None))


@contextlib.contextmanager
def acting(production):
    _acting.append(production)
    try:
        yield
    finally:
        _acting.pop()


def check_floor(where):
    held = floor(where)
    if held and (not _acting or _acting[-1] != held["production"]):
        raise Refused(f"the studio production {held['name']!r} is working on this timeline, so nothing was changed. Hand the change in with create__studio "
                      f"action=submit, or give the timeline back with action=pause id={held['production']}")


@contextlib.contextmanager
def door(tool, where=None, needs_floor=True):
    """Inside another door this only checks the floor. The result is told with entry['status'] and entry['reason']; an exception decides by itself."""
    if needs_floor:
        check_floor(where)
    if _inside:
        yield {}  # the outer door keeps the journal
        return
    with M._file_lock("edit.lock", WAIT, "Another session is changing the timeline; nothing was changed. Try again when it has finished."):
        if needs_floor:
            check_floor(where)  # somebody may have taken it while we waited
        entry = _begin(tool, where, _acting[-1] if _acting else None)
        _inside.append(entry)
        try:
            yield entry
        except BaseException as exc:
            _end(entry, "unknown" if half_done(exc, entry["sent"]) else "failed", f"{type(exc).__name__}: {exc}")
            raise
        else:
            status = {"started": "done", "failed": "unknown" if entry["sent"] else "failed"}.get(entry["status"], entry["status"])
            _end(entry, status, entry.get("reason") or "")
        finally:
            _inside.pop()


def sent():
    return _inside[-1]["sent"] if _inside else 0


def half_done(exc, count):
    return isinstance(exc, TimeoutError) or count > 0


def unknown(where=None):
    return [d for d in store.every("write") if d["status"] == "unknown" and (where is None or d["where"] in (where, None))]


def settle(where=None):
    """Somebody looked at the timeline: the open questions about it are closed."""
    def edit(docs):
        # with the lock held nothing is running, so "started" means the program died in it
        seen = [{**d, "status": "settled"} for d in docs.values() if d["status"] in ("unknown", "started") and (where is None or d["where"] in (where, None))]
        return seen, [], len(seen)
    with M._file_lock("edit.lock", WAIT, "Another session is changing the timeline; try again when it has finished."):
        return store.change("write", edit)
