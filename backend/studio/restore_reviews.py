"""Short-lived, session-owned backup uploads awaiting a destination review."""
import asyncio
import contextlib
import json
import sqlite3
from pathlib import Path

from . import storage
from .store import Conflict, encode, now, uid

TTL = 60 * 60
active = set()


def migrate(store):
    store.execute('''CREATE TABLE IF NOT EXISTS restore_reviews(
        id TEXT PRIMARY KEY,session TEXT NOT NULL,path TEXT NOT NULL,volume TEXT NOT NULL,
        state TEXT NOT NULL,expires REAL NOT NULL,preview TEXT)''')


def begin(store, session):
    migrate(store)
    identifier = uid()
    path = storage.cache_file('restore-' + identifier + '.zip')
    store.execute('INSERT INTO restore_reviews VALUES(?,?,?,?,?,?,NULL)',
                  (identifier, session['hash'], str(path), storage.identity(path.parent), 'uploading', now() + TTL))
    active.add(identifier)
    return identifier, path


def remove(store, row):
    path = Path(row['path'])
    if path.name != 'restore-' + row['id'] + '.zip':
        raise ValueError('Unrecognized staged backup path.')
    storage.reject_links(path)
    # Retain the cleanup record while a removable drive is disconnected.
    if path.parent.exists() and storage.identity(path.parent) == row['volume']:
        path.unlink(missing_ok=True)
        store.execute('DELETE FROM restore_reviews WHERE id=?', (row['id'],))


def expire(store):
    migrate(store)
    for row in store.all('SELECT * FROM restore_reviews WHERE expires <= ?', (now(),)):
        if row['id'] not in active:
            with contextlib.suppress(OSError, ValueError):
                remove(store, row)


def finish(store, row):
    """Leave an expired cleanup record if the staging drive is temporarily unavailable."""
    store.execute('UPDATE restore_reviews SET expires=0 WHERE id=?', (row['id'],))
    with contextlib.suppress(OSError, ValueError):
        remove(store, row)


async def housekeeping(store):
    while True:
        with contextlib.suppress(OSError, sqlite3.OperationalError):
            await asyncio.to_thread(expire, store)
        await asyncio.sleep(60)


def owned(store, identifier, session):
    migrate(store)
    row = store.one('SELECT * FROM restore_reviews WHERE id=? AND session=?', (identifier, session['hash']))
    if not row or row['expires'] <= now():
        raise ValueError('This backup review expired. Choose the backup file again.')
    if row['state'] != 'ready':
        raise Conflict('This backup is already being processed. Check My productions for the restored project.')
    return row


def ready(store, identifier, preview):
    expires = now() + TTL
    store.execute("UPDATE restore_reviews SET state='ready',preview=?,expires=? WHERE id=?",
                  (encode(preview), expires, identifier))
    return {**preview, 'review_id': identifier, 'expires': expires}


def claim(store, identifier, session):
    with store.transaction():
        row = owned(store, identifier, session)
        path = Path(row['path'])
        if not path.is_file() or storage.identity(path.parent) != row['volume']:
            raise ValueError('Reconnect the drive holding the uploaded backup, or choose the file again.')
        storage.reject_links(path)
        store.execute("UPDATE restore_reviews SET state='restoring' WHERE id=?", (identifier,))
    active.add(identifier)
    return row, path, json.loads(row['preview'])
