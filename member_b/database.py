"""SQLite 数据持久化模块（M4）。

用户、群组、群成员和聊天记录统一使用服务端生成的字符串 ID，
与 docs/protocol.md 中的 user_id / target.id 保持一致。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import uuid
import random
from datetime import datetime
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from member_b.social import SocialRepository


def utc_now() -> str:
    """返回 UTC ISO 8601 时间，统一使用 Z 结尾。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


ANONYMOUS_NAMES = (
    "香菇", "南瓜", "草莓", "蓝莓", "樱桃", "柠檬", "橘子", "桃子",
    "西瓜", "蜜瓜", "葡萄", "芒果", "苹果", "梨子", "菠萝", "椰子",
    "土豆", "番茄", "萝卜", "胡萝卜", "黄瓜", "茄子", "玉米", "青豆",
    "菠菜", "芹菜", "蘑菇", "板栗", "花生", "核桃", "杏仁", "腰果",
    "咖啡", "奶茶", "柚子", "荔枝", "龙眼", "石榴", "山楂", "枇杷",
    "仙人掌", "向日葵", "栀子", "茉莉", "玫瑰", "薰衣草", "蒲公英", "雏菊",
    "松树", "竹子", "柳叶", "银杏", "枫叶", "芦苇", "小溪", "溪谷",
    "云朵", "星河", "月光", "晨曦", "晚霞", "微风", "细雨", "雪花",
    "山雀", "燕子", "猫头鹰", "白鹭", "狐狸", "松鼠", "小熊", "小鹿",
    "海豚", "鲸鱼", "海星", "贝壳", "珊瑚", "海龟", "企鹅", "树懒",
    "火柴", "书签", "纸鹤", "糖果", "饼干", "布丁", "泡泡", "铅笔",
    "橡皮", "相册", "信封", "风铃", "铃铛", "灯笼", "彩虹", "星星",
    "雨伞", "小船", "帆船", "路灯", "落叶", "蒲草", "棉花", "薄荷",
)


class Database(SocialRepository):
    """轻量 SQLite 仓储层；单实例连接由 RLock 保护，适合本课程项目。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        db_path = db_path or os.getenv("CHATROOM_DB_PATH", "data/chatroom.db")
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.db_path,
            timeout=10,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 10000")
        if self.db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self.initialize()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """提供事务上下文；发生异常时自动回滚。"""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def initialize(self) -> None:
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS groups (
                    group_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    owner_id TEXT,
                    is_public INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(owner_id) REFERENCES users(user_id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS group_members (
                    group_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'member',
                    joined_at TEXT NOT NULL,
                    PRIMARY KEY(group_id, user_id),
                    FOREIGN KEY(group_id) REFERENCES groups(group_id) ON DELETE CASCADE,
                    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_type TEXT NOT NULL CHECK(conversation_type IN ('private', 'group')),
                    sender_id TEXT NOT NULL,
                    target_user_id TEXT,
                    group_id TEXT,
                    content TEXT NOT NULL,
                    message_type TEXT NOT NULL DEFAULT 'text',
                    created_at TEXT NOT NULL,
                    is_recalled INTEGER NOT NULL DEFAULT 0,
                    recalled_at TEXT,
                    FOREIGN KEY(sender_id) REFERENCES users(user_id),
                    FOREIGN KEY(target_user_id) REFERENCES users(user_id),
                    FOREIGN KEY(group_id) REFERENCES groups(group_id),
                    CHECK (
                        (conversation_type = 'private' AND target_user_id IS NOT NULL AND group_id IS NULL)
                        OR
                        (conversation_type = 'group' AND target_user_id IS NULL AND group_id IS NOT NULL)
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_messages_private
                    ON messages(conversation_type, sender_id, target_user_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_messages_group
                    ON messages(conversation_type, group_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_messages_created_at
                    ON messages(created_at);

                CREATE TABLE IF NOT EXISTS private_inbox (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT NOT NULL UNIQUE REFERENCES messages(message_id) ON DELETE CASCADE,
                    recipient TEXT NOT NULL REFERENCES users(user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_private_inbox_recipient
                    ON private_inbox(recipient, seq);

                CREATE TABLE IF NOT EXISTS anonymous_assignments (
                    group_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    period_key TEXT NOT NULL,
                    anonymous_name TEXT NOT NULL,
                    assigned_at TEXT NOT NULL,
                    PRIMARY KEY(group_id, user_id, period_key),
                    FOREIGN KEY(group_id) REFERENCES groups(group_id) ON DELETE CASCADE,
                    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_anonymous_assignments_period
                    ON anonymous_assignments(group_id, period_key, anonymous_name);
                """
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
            if "client_request_id" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN client_request_id TEXT")
            # M7：VIP 消息样式（JSON 字符串，None 表示无样式），历史回放与实时消息共用同一列
            if "style" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN style TEXT")
            if "anonymous_name" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN anonymous_name TEXT")
            if "is_recalled" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN is_recalled INTEGER NOT NULL DEFAULT 0")
            if "recalled_at" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN recalled_at TEXT")
            conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_request
                            ON messages(sender_id, client_request_id)""")
            user_columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
            if "display_name" not in user_columns:
                conn.execute("ALTER TABLE users ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
            if "bio" not in user_columns:
                conn.execute("ALTER TABLE users ADD COLUMN bio TEXT NOT NULL DEFAULT ''")
            if "avatar_type" not in user_columns:
                conn.execute("ALTER TABLE users ADD COLUMN avatar_type TEXT NOT NULL DEFAULT 'preset'")
            if "avatar_key" not in user_columns:
                conn.execute("ALTER TABLE users ADD COLUMN avatar_key TEXT NOT NULL DEFAULT 'avatar_1'")
            if "avatar_data" not in user_columns:
                conn.execute("ALTER TABLE users ADD COLUMN avatar_data TEXT NOT NULL DEFAULT ''")
            if "is_vip" not in user_columns:
                conn.execute("ALTER TABLE users ADD COLUMN is_vip INTEGER NOT NULL DEFAULT 0")
            if "account_number" not in user_columns:
                conn.execute("ALTER TABLE users ADD COLUMN account_number TEXT")
            next_account = max(10000001, int(conn.execute(
                "SELECT COALESCE(MAX(CAST(account_number AS INTEGER)),10000000)+1 FROM users"
            ).fetchone()[0]))
            for existing in conn.execute("SELECT user_id FROM users WHERE account_number IS NULL ORDER BY created_at,rowid").fetchall():
                while conn.execute("SELECT 1 FROM users WHERE username=? OR account_number=?", (str(next_account), str(next_account))).fetchone():
                    next_account += 1
                conn.execute("UPDATE users SET account_number=? WHERE user_id=?", (str(next_account), existing['user_id']))
                next_account += 1
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_account_number ON users(account_number)")
            conn.execute(
                "UPDATE users SET display_name=TRIM(display_name) "
                "WHERE display_name IS NULL OR TRIM(display_name)=''"
            )
            conn.execute(
                "UPDATE users SET display_name=username "
                "WHERE display_name IS NULL OR TRIM(display_name)=''"
            )
            conn.execute(
                """INSERT OR IGNORE INTO groups
                   (group_id, name, owner_id, is_public, created_at)
                   VALUES ('public', '公共聊天室', NULL, 1, ?)""",
                (utc_now(),),
            )
            self.initialize_social(conn)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- 用户 ----
    def create_user(
        self,
        username: str,
        password_salt: str,
        password_hash: str,
        user_id: str | None = None,
        *,
        is_vip: int = 0,
    ) -> dict[str, Any]:
        user_id = user_id or f"u_{uuid.uuid4().hex}"
        created_at = utc_now()
        with self.connection() as conn:
            number = max(10000001, int(conn.execute(
                "SELECT COALESCE(MAX(CAST(account_number AS INTEGER)),10000000)+1 FROM users"
            ).fetchone()[0]))
            while conn.execute("SELECT 1 FROM users WHERE username=? OR account_number=?", (str(number), str(number))).fetchone():
                number += 1
            conn.execute(
                """INSERT INTO users
                   (user_id, username, password_salt, password_hash, created_at, is_vip,
                    display_name, bio, avatar_type, avatar_key, avatar_data, account_number)
                   VALUES (?, ?, ?, ?, ?, ?, ?, '', 'preset', 'avatar_1', '', ?)""",
                (user_id, username, password_salt, password_hash, created_at,
                 1 if is_vip else 0, username, str(number)),
            )
            # 新注册用户默认加入协议示例中的 public 群聊。
            conn.execute(
                "INSERT OR IGNORE INTO group_members(group_id, user_id, role, joined_at) VALUES ('public', ?, 'member', ?)",
                (user_id, created_at),
            )
            self._notification(conn, user_id, 'group', 'welcome:public', dict(
                group_id='public', group_name='公共聊天室', action='welcome', actor_id=user_id, actor_name=username))
        return {
            "user_id": user_id,
            "username": username,
            "password_salt": password_salt,
            "password_hash": password_hash,
            "created_at": created_at,
            "is_vip": 1 if is_vip else 0,
            "account_number": str(number),
        }

    def set_vip(self, user_id: str, enabled: bool = True) -> bool:
        """设置 VIP 标记；返回是否命中用户（M7 权限由服务端维护）。"""
        with self.connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET is_vip = ? WHERE user_id = ?",
                (1 if enabled else 0, user_id),
            )
            return cursor.rowcount > 0

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE account_number=? OR username=? ORDER BY account_number=? DESC LIMIT 1", (username, username, username)).fetchone()
            return dict(row) if row else None

    def get_user_by_account_number(self, account_number: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM users WHERE account_number=?', (account_number,)).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute(
                """SELECT user_id, username, display_name, bio, avatar_type,
                          avatar_key, avatar_data, created_at, is_vip, account_number
                   FROM users WHERE user_id = ?""",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT user_id, username, display_name, bio, avatar_type,
                          avatar_key, avatar_data, created_at, is_vip, account_number
                   FROM users ORDER BY username COLLATE NOCASE"""
            ).fetchall()
            return [dict(row) for row in rows]

    def update_user_profile(
        self,
        user_id: str,
        *,
        display_name: str,
        bio: str,
        avatar_type: str,
        avatar_key: str,
        avatar_data: str,
    ) -> dict[str, Any]:
        display_name = display_name.strip()
        bio = bio.strip()
        if not (1 <= len(display_name) <= 24):
            raise ValueError("昵称长度应为 1～24 个字符")
        if len(bio) > 200:
            raise ValueError("简介不能超过 200 个字符")
        if avatar_type not in ("preset", "upload"):
            raise ValueError("头像类型只能为 preset 或 upload")
        if avatar_type == "preset":
            if not isinstance(avatar_key, str) or not avatar_key.startswith("avatar_"):
                raise ValueError("头像预设项无效")
            avatar_data = ""
        else:
            if not isinstance(avatar_data, str) or not avatar_data:
                raise ValueError("请上传头像图片")
            if len(avatar_data) > 450000:
                raise ValueError("头像数据过大，请选择更小的图片")
            avatar_key = ""
        with self.connection() as conn:
            cur = conn.execute(
                """UPDATE users SET display_name=?, bio=?, avatar_type=?,
                                    avatar_key=?, avatar_data=? WHERE user_id=?""",
                (display_name, bio, avatar_type, avatar_key, avatar_data, user_id),
            )
            if cur.rowcount != 1:
                raise ValueError("用户不存在")
        profile = self.get_user_by_id(user_id)
        if profile is None:
            raise ValueError("用户不存在")
        return profile

    # ---- 群组 ----
    def create_group(self, name: str, owner_id: str) -> dict[str, Any]:
        group_id = f"g_{uuid.uuid4().hex}"
        created_at = utc_now()
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO groups(group_id, name, owner_id, is_public, created_at) VALUES (?, ?, ?, 0, ?)",
                (group_id, name, owner_id, created_at),
            )
            conn.execute(
                "INSERT INTO group_members(group_id, user_id, role, joined_at) VALUES (?, ?, 'owner', ?)",
                (group_id, owner_id, created_at),
            )
        return {"group_id": group_id, "name": name, "owner_id": owner_id, "created_at": created_at}

    def get_group(self, group_id: str) -> dict[str, Any] | None:
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM groups WHERE group_id = ?", (group_id,)).fetchone()
            return dict(row) if row else None

    def add_group_member(self, group_id: str, user_id: str) -> bool:
        with self.connection() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO group_members(group_id, user_id, role, joined_at) VALUES (?, ?, 'member', ?)",
                (group_id, user_id, utc_now()),
            )
            return cur.rowcount > 0

    def is_group_member(self, group_id: str, user_id: str) -> bool:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
                (group_id, user_id),
            ).fetchone()
            return row is not None

    def list_group_member_ids(self, group_id: str) -> list[str]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT user_id FROM group_members WHERE group_id = ? ORDER BY joined_at, rowid",
                (group_id,),
            ).fetchall()
            return [str(row["user_id"]) for row in rows]

    def list_user_groups(self, user_id: str) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT g.group_id, g.name, g.owner_id, g.is_public, g.created_at, gm.role
                   FROM groups g JOIN group_members gm ON gm.group_id = g.group_id
                   WHERE gm.user_id = ? ORDER BY g.is_public DESC, g.name COLLATE NOCASE""",
                (user_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    # ---- 消息持久化 ----
    def insert_private_message(
        self,
        sender_id: str,
        target_user_id: str,
        content: str,
        message_type: str = "text",
        *,
        queue_delivery: bool = False,
        request_id: str | None = None,
        style: str | None = None,
    ) -> dict[str, Any]:
        return self._insert_message(sender_id, content, message_type, request_id,
                                    target_user_id=target_user_id, queue_delivery=queue_delivery,
                                    style=style)

    def pending_private(self, recipient: str, after_seq: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT i.seq, m.message_id, m.content, m.created_at, m.sender_id, m.target_user_id,
                          m.style, u.username AS sender_name
                   FROM private_inbox i JOIN messages m ON m.message_id=i.message_id
                   JOIN users u ON u.user_id=m.sender_id
                   WHERE i.recipient=? AND i.seq>? AND m.is_recalled=0
                   ORDER BY i.seq LIMIT 100""",
                (recipient, after_seq),
            ).fetchall()
        return [dict(row) for row in rows]

    def confirm_private(self, recipient: str, message_id: str) -> None:
        with self.connection() as conn:
            conn.execute("DELETE FROM private_inbox WHERE recipient=? AND message_id=?", (recipient, message_id))

    def recall_message(
        self,
        message_id: str,
        requester_id: str,
        *,
        window_seconds: int = 120,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """撤回本人发送的普通聊天消息，并原子更新消息和离线投递状态。"""
        if not isinstance(message_id, str) or not message_id.strip():
            raise ValueError("message_id 不能为空")
        if not isinstance(window_seconds, int) or window_seconds < 0:
            raise ValueError("撤回时间窗口配置无效")

        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=timezone.utc)

        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            if row is None:
                raise LookupError("消息不存在或已被删除")
            if row["sender_id"] != requester_id:
                raise PermissionError("只能撤回自己发送的消息")
            if bool(row["is_recalled"]):
                return {**dict(row), "already_recalled": True}
            if row["message_type"] not in ("text", "anonymous"):
                raise ValueError("该类型消息不支持撤回")

            created_at = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            elapsed = (current_time - created_at).total_seconds()
            if elapsed < 0 or elapsed > window_seconds:
                raise TimeoutError("消息发送已超过 2 分钟，不能撤回")

            recalled_at = current_time.astimezone(timezone.utc).isoformat(
                timespec="seconds"
            ).replace("+00:00", "Z")
            conn.execute(
                """UPDATE messages
                   SET content = '该消息已撤回', is_recalled = 1, recalled_at = ?
                   WHERE message_id = ? AND is_recalled = 0""",
                (recalled_at, message_id),
            )
            if row["conversation_type"] == "private":
                conn.execute("DELETE FROM private_inbox WHERE message_id = ?", (message_id,))
            updated = conn.execute(
                "SELECT * FROM messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            return {**dict(updated), "already_recalled": False}

    def assign_anonymous_name(
        self,
        group_id: str,
        user_id: str,
        *,
        period_key: str | None = None,
    ) -> str:
        key = period_key or datetime.now().astimezone().date().isoformat()
        with self.connection() as conn:
            row = conn.execute(
                """SELECT anonymous_name FROM anonymous_assignments
                   WHERE group_id=? AND user_id=? AND period_key=?""",
                (group_id, user_id, key),
            ).fetchone()
            if row:
                return str(row["anonymous_name"])

            used = {
                str(item["anonymous_name"])
                for item in conn.execute(
                    """SELECT anonymous_name FROM anonymous_assignments
                       WHERE group_id=? AND period_key=?""",
                    (group_id, key),
                ).fetchall()
            }
            available = [name for name in ANONYMOUS_NAMES if name not in used]
            if available:
                name = random.SystemRandom().choice(available)
            else:
                name = random.SystemRandom().choice(ANONYMOUS_NAMES)

            conn.execute(
                """INSERT OR IGNORE INTO anonymous_assignments
                   (group_id, user_id, period_key, anonymous_name, assigned_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (group_id, user_id, key, name, utc_now()),
            )

            row = conn.execute(
                """SELECT anonymous_name FROM anonymous_assignments
                   WHERE group_id=? AND user_id=? AND period_key=?""",
                (group_id, user_id, key),
            ).fetchone()
            return str(row["anonymous_name"])

    def insert_group_message(
        self,
        sender_id: str,
        group_id: str,
        content: str,
        message_type: str = "text",
        *,
        request_id: str | None = None,
        style: str | None = None,
        anonymous_name: str | None = None,
    ) -> dict[str, Any]:
        return self._insert_message(
            sender_id,
            content,
            message_type,
            request_id,
            group_id=group_id,
            style=style,
            anonymous_name=anonymous_name,
        )

    def _insert_message(self, sender_id, content, message_type, request_id, *,
                        group_id=None, target_user_id=None, queue_delivery=False,
                        style=None, anonymous_name=None):
        message = {
            "message_id": f"msg_{uuid.uuid4().hex}",
            "conversation_type": "group" if group_id is not None else "private",
            "sender_id": sender_id,
            "group_id": group_id,
            "target_user_id": target_user_id,
            "content": content,
            "message_type": message_type,
            "created_at": utc_now(),
            "client_request_id": request_id or None,
            "style": style,
            "anonymous_name": anonymous_name if message_type == "anonymous" else None,
        }
        with self.connection() as conn:
            inserted = conn.execute(
                """INSERT INTO messages
                   (message_id, conversation_type, sender_id, target_user_id, group_id, content,
                    message_type, created_at, client_request_id, style, anonymous_name)
                   VALUES (:message_id, :conversation_type, :sender_id, :target_user_id, :group_id,
                           :content, :message_type, :created_at, :client_request_id, :style,
                           :anonymous_name)
                   ON CONFLICT(sender_id, client_request_id) DO NOTHING""", message).rowcount
            if not inserted:
                row = conn.execute("SELECT * FROM messages WHERE sender_id=? AND client_request_id=?",
                                   (sender_id, request_id)).fetchone()
                compare_fields = [
                    "group_id",
                    "target_user_id",
                    "message_type",
                    "anonymous_name",
                    "style",
                ]
                # Recall replaces the visible body with a tombstone. The original
                # request ID remains idempotent, but must never re-deliver that body.
                if not bool(row["is_recalled"]):
                    compare_fields.append("content")
                if any(row[k] != message[k] for k in compare_fields):
                    raise ValueError("请求编号已用于其他消息")
                waiting = conn.execute("SELECT 1 FROM private_inbox WHERE message_id=?",
                                       (row["message_id"],)).fetchone()
                return {**dict(row), "duplicate": True, "awaiting_receipt": bool(waiting)}
            if queue_delivery:
                conn.execute("INSERT INTO private_inbox (message_id, recipient) VALUES (?, ?)",
                             (message["message_id"], target_user_id))
        return message

    @staticmethod
    def _escape_like(value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def list_private_contacts(self, user_id: str) -> list[dict[str, Any]]:
        """Both participants can rediscover their own conversations after logging in."""
        with self._lock:
            rows = self._conn.execute(
                """SELECT u.user_id, u.username
                   FROM (
                       SELECT target_user_id AS peer_id, created_at FROM messages
                       WHERE conversation_type='private' AND sender_id=?
                       UNION ALL
                       SELECT sender_id AS peer_id, created_at FROM messages
                       WHERE conversation_type='private' AND target_user_id=?
                   ) AS activity JOIN users AS u ON u.user_id=activity.peer_id
                   GROUP BY u.user_id, u.username
                   ORDER BY MAX(activity.created_at) DESC, u.username""",
                (user_id, user_id),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_private_history(
        self,
        user_a: str,
        user_b: str,
        *,
        limit: int = 100,
        start_time: str | None = None,
        end_time: str | None = None,
        keyword: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = """SELECT m.message_id, m.conversation_type, m.sender_id, m.target_user_id,
                        m.content, m.message_type, m.created_at, m.client_request_id, m.style,
                        m.is_recalled, m.recalled_at,
                        s.username AS sender_username, s.display_name AS sender_display_name,
                        s.bio AS sender_bio, s.avatar_type AS sender_avatar_type,
                        s.avatar_key AS sender_avatar_key, s.avatar_data AS sender_avatar_data,
                        t.username AS target_username
                 FROM messages m
                 JOIN users s ON s.user_id = m.sender_id
                 JOIN users t ON t.user_id = m.target_user_id
                 WHERE m.conversation_type = 'private'
                   AND ((m.sender_id = ? AND m.target_user_id = ?)
                     OR (m.sender_id = ? AND m.target_user_id = ?))"""
        params: list[Any] = [user_a, user_b, user_b, user_a]
        if start_time:
            sql += " AND m.created_at >= ?"
            params.append(start_time)
        if end_time:
            sql += " AND m.created_at <= ?"
            params.append(end_time)
        if keyword:
            sql += " AND m.content LIKE ? ESCAPE '\\'"
            params.append(f"%{self._escape_like(keyword)}%")
        sql += " ORDER BY m.created_at DESC, m.rowid DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in reversed(rows)]

    def get_group_history(
        self,
        group_id: str,
        *,
        limit: int = 100,
        start_time: str | None = None,
        end_time: str | None = None,
        keyword: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = """SELECT m.message_id, m.conversation_type, m.sender_id, m.group_id,
                        m.content, m.message_type, m.anonymous_name, m.created_at, m.client_request_id,
                        m.style, m.is_recalled, m.recalled_at,
                        s.username AS sender_username, s.display_name AS sender_display_name,
                        s.bio AS sender_bio, s.avatar_type AS sender_avatar_type,
                        s.avatar_key AS sender_avatar_key, s.avatar_data AS sender_avatar_data
                 FROM messages m JOIN users s ON s.user_id = m.sender_id
                 WHERE m.conversation_type = 'group' AND m.group_id = ?"""
        params: list[Any] = [group_id]
        if start_time:
            sql += " AND m.created_at >= ?"
            params.append(start_time)
        if end_time:
            sql += " AND m.created_at <= ?"
            params.append(end_time)
        if keyword:
            sql += " AND m.content LIKE ? ESCAPE '\\'"
            params.append(f"%{self._escape_like(keyword)}%")
        sql += " ORDER BY m.created_at DESC, m.rowid DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        with self.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in reversed(rows)]
