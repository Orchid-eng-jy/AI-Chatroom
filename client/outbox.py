"""Ordered local chat messages awaiting server confirmation for one login."""
import json
import os
from pathlib import Path
import sqlite3


def storage_path():
    custom = os.getenv('CHATROOM_OUTBOX_PATH')
    if custom:
        return Path(custom)
    base = Path(os.getenv('LOCALAPPDATA') or Path.home() / '.local' / 'share') / 'AI-Chatroom'
    base.mkdir(parents=True, exist_ok=True)
    return base / 'outbox.sqlite3'


class Outbox:
    def __init__(self, server, user_id, *, demo=False):
        path = ":memory:" if demo else storage_path()
        self.owner = (server, user_id)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("""CREATE TABLE IF NOT EXISTS outbox (
                seq INTEGER PRIMARY KEY, server TEXT NOT NULL, user_id TEXT NOT NULL,
                request_id TEXT NOT NULL UNIQUE, conversation_id TEXT NOT NULL,
                name TEXT NOT NULL, content TEXT NOT NULL, timestamp TEXT NOT NULL,
                style TEXT,
                anonymous INTEGER NOT NULL DEFAULT 0)""")
            # 兼容两类旧库：M7 之前没有 style 列，匿名功能之前没有 anonymous 列
            columns = {row["name"] for row in self.db.execute("PRAGMA table_info(outbox)")}
            if "style" not in columns:
                self.db.execute("ALTER TABLE outbox ADD COLUMN style TEXT")
            if "anonymous" not in columns:
                self.db.execute("ALTER TABLE outbox ADD COLUMN anonymous INTEGER NOT NULL DEFAULT 0")
            rows = self.db.execute("""SELECT * FROM outbox WHERE server=? AND user_id=?
                                      ORDER BY seq""", self.owner)
            self.items = {row["request_id"]: dict(row) for row in rows}
        except sqlite3.Error:
            self.db.close()
            raise

    def add(self, request_id, conversation_id, name, content, timestamp, *,
            anonymous=False, style=None):
        item = dict(request_id=request_id, conversation_id=conversation_id, name=name,
                    content=content, timestamp=timestamp, anonymous=bool(anonymous),
                    style=json.dumps(style, ensure_ascii=False) if style and not anonymous else None)
        with self.db:
            self.db.execute("""INSERT INTO outbox
                (server, user_id, request_id, conversation_id, name, content, timestamp, style, anonymous)
                VALUES (:server, :user_id, :request_id, :conversation_id, :name, :content,
                        :timestamp, :style, :anonymous)""",
                dict(item, server=self.owner[0], user_id=self.owner[1]))
        self.items[request_id] = item
        return item

    def remove(self, request_id):
        with self.db:
            self.db.execute("DELETE FROM outbox WHERE server=? AND user_id=? AND request_id=?",
                            (*self.owner, request_id))
        self.items.pop(request_id, None)

    @staticmethod
    def style_of(item):
        """把库里存的 JSON 样式还原成字典。"""
        if item.get('anonymous'):
            return None
        raw = item.get("style")
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def close(self):
        self.db.close()
