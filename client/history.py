"""Account-scoped, durable chat history and literal keyword/date searching."""
import json
from datetime import datetime, timedelta, timezone


def utc_timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00", "Z")


def date_filters(start, end):
    """Convert inclusive local calendar dates to server UTC bounds."""
    result = {}
    try:
        if start:
            result["start_time"] = utc_timestamp(datetime.strptime(start, "%Y-%m-%d").isoformat())
        if end:
            last_second = datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1, seconds=-1)
            result["end_time"] = utc_timestamp(last_second.isoformat())
    except (ValueError, OverflowError):
        raise ValueError("日期请填写 YYYY-MM-DD，例如 2026-11-24。") from None
    if start and end and result["start_time"] > result["end_time"]:
        raise ValueError("开始日期不能晚于结束日期。")
    return result


class HistoryCache:
    def __init__(self, db, owner):
        self.db = db
        self.owner = owner  # (server endpoint, authenticated user ID)
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS history_messages (
                server TEXT NOT NULL, user_id TEXT NOT NULL, cid TEXT NOT NULL,
                message_id TEXT NOT NULL, timestamp TEXT NOT NULL, content TEXT NOT NULL,
                body TEXT NOT NULL, status TEXT,
                PRIMARY KEY (server, user_id, cid, message_id))""")
            db.execute("""CREATE INDEX IF NOT EXISTS idx_history_time
                          ON history_messages(server, user_id, cid, timestamp)""")
            db.execute("""CREATE TABLE IF NOT EXISTS history_conversations (
                server TEXT NOT NULL, user_id TEXT NOT NULL, cid TEXT NOT NULL,
                name TEXT NOT NULL, kind TEXT NOT NULL,
                PRIMARY KEY (server, user_id, cid))""")
        # Import the previous local private-history table without deleting it.
        legacy = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='private_history'").fetchone()
        if legacy:
            rows = db.execute("""SELECT cid, body, status FROM private_history
                WHERE server=? AND user_id=? AND NOT EXISTS (
                    SELECT 1 FROM history_messages h WHERE h.server=private_history.server
                    AND h.user_id=private_history.user_id AND h.cid=private_history.cid
                    AND h.message_id=private_history.message_id)""", owner).fetchall()
            for cid, body, status in rows:
                message = json.loads(body)
                if status:
                    message["status"] = status
                self.save(cid, [message])

    def save_conversation(self, cid, name, kind):
        with self.db:
            self.db.execute("""INSERT INTO history_conversations VALUES (?,?,?,?,?)
                ON CONFLICT(server,user_id,cid) DO UPDATE SET name=excluded.name,kind=excluded.kind""",
                (*self.owner, cid, name, kind))

    def conversations(self):
        rows = self.db.execute("""SELECT cid AS id, name, kind FROM history_conversations
            WHERE server=? AND user_id=? ORDER BY rowid""", self.owner)
        return [dict(row) for row in rows]

    def save(self, cid, messages):
        if any(m["conversation_id"] != cid for m in messages):
            raise ValueError("缓存消息与会话不匹配")
        rows = [(*self.owner, cid, m["message_id"], utc_timestamp(m["timestamp"]), m["content"],
                 json.dumps(m, ensure_ascii=False), m.get("status")) for m in messages]
        with self.db:
            self.db.executemany("""INSERT INTO history_messages VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(server, user_id, cid, message_id) DO UPDATE SET
                timestamp=excluded.timestamp, content=excluded.content, body=excluded.body,
                status=COALESCE(excluded.status, history_messages.status)""", rows)

    def read(self, cid, keyword="", start_time=None, end_time=None, limit=500):
        sql = "SELECT body, status FROM history_messages WHERE server=? AND user_id=? AND cid=?"
        params = [*self.owner, cid]
        if keyword:
            literal = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            sql += " AND content LIKE ? ESCAPE '\\'"
            params.append("%" + literal + "%")
        if start_time:
            sql += " AND timestamp>=?"
            params.append(start_time)
        if end_time:
            sql += " AND timestamp<=?"
            params.append(end_time)
        sql += " ORDER BY timestamp DESC, rowid DESC LIMIT ?"
        params.append(limit)
        messages = []
        for body, status in reversed(self.db.execute(sql, params).fetchall()):
            message = json.loads(body)
            if status:
                message["status"] = status
            messages.append(message)
        return messages
