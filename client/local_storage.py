"""Retention choices affect only the current account's local SQLite rows."""
import json
import sqlite3

from .history import HistoryCache
from .outbox import Outbox, storage_path


def purge_local(server, user_id, *, pending=False, history=False):
    path = storage_path()
    if not path.exists():
        return
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        names = (['outbox'] if pending else []) + (['history_messages', 'history_conversations', 'private_history'] if history else [])
        for name in names:
            if name in tables:
                db.execute(f'DELETE FROM {name} WHERE server=? AND user_id=?', (server, user_id))


def open_storage(server, user_id, *, keep_pending=True, keep_history=True, demo=False):
    if not demo and (not keep_pending or not keep_history):
        purge_local(server, user_id, pending=not keep_pending, history=not keep_history)
    outbox = Outbox(server, user_id, demo=demo or not keep_pending)
    extra = None
    if keep_pending == keep_history or demo:
        db = outbox.db
    else:
        extra = sqlite3.connect(str(storage_path()) if keep_history else ':memory:')
        extra.row_factory = sqlite3.Row
        db = extra
    try:
        history = HistoryCache(db, outbox.owner)
    except Exception:
        outbox.close()
        if extra:
            extra.close()
        raise
    return outbox, history, extra


def change_storage(outbox, history, extra, **choices):
    owner = outbox.owner
    pending = list(outbox.items.values())
    rows = history.db.execute('SELECT cid,body,status FROM history_messages WHERE server=? AND user_id=?', owner).fetchall()
    conversations = history.conversations()
    new_outbox, new_history, new_extra = open_storage(*owner, **choices)
    for cid, body, status in rows:
        message = json.loads(body)
        if status:
            message['status'] = status
        new_history.save(cid, [message])
    for conv in conversations:
        new_history.save_conversation(conv['id'], conv['name'], conv['kind'])
    for item in pending:
        if item['request_id'] not in new_outbox.items:
            new_outbox.add(item['request_id'], item['conversation_id'], item['name'], item['content'], item['timestamp'],
                           anonymous=bool(item.get('anonymous')), style=Outbox.style_of(item))
    if extra:
        extra.close()
    outbox.close()
    return new_outbox, new_history, new_extra
