"""One small SQLite file for everything the creative tools remember. It stays on this computer, in the bridge folder.

SQLite because several MCP clients can run at once: each change is one transaction, so nobody loses a lesson."""
import contextlib
import json
import os
import sqlite3
import time

import mcp_server as M


def path():
    return os.path.join(M.DIR, "creative.db")


@contextlib.contextmanager
def _open(write=False):
    db = sqlite3.connect(path(), timeout=15, isolation_level=None)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS docs (kind TEXT, id TEXT, body TEXT, changed REAL, PRIMARY KEY (kind, id))")
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        if write:
            db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.close()


def get(kind, key):
    with _open() as db:
        row = db.execute("SELECT body FROM docs WHERE kind=? AND id=?", (kind, key)).fetchone()
    return json.loads(row[0]) if row else None


def every(kind):
    with _open() as db:
        return [json.loads(r[0]) for r in db.execute("SELECT body FROM docs WHERE kind=? ORDER BY changed DESC, rowid DESC", (kind,))]


def change(kind, edit):
    """edit(docs) gets {id: doc} and returns (docs to save, ids to delete, result), all in one transaction."""
    with _open(write=True) as db:
        docs = {r[0]: json.loads(r[1]) for r in db.execute("SELECT id, body FROM docs WHERE kind=?", (kind,))}
        save, delete, result = edit(docs)
        for doc in save:
            db.execute("INSERT OR REPLACE INTO docs VALUES (?,?,?,?)", (kind, doc["id"], json.dumps(doc, ensure_ascii=False), time.time()))
        for key in delete:
            db.execute("DELETE FROM docs WHERE kind=? AND id=?", (kind, key))
    return result


def put(kind, doc):
    return change(kind, lambda _: ([doc], [], doc))
