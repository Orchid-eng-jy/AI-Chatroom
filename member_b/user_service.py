"""用户认证服务（M2），用户信息和密码哈希由 SQLite 持久化（M4）。"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import uuid
from dataclasses import dataclass

from member_b.database import Database

PASSWORD_ITERATIONS = 120_000


class UserAlreadyExistsError(ValueError):
    """用户名已经存在。"""


class InvalidCredentialsError(ValueError):
    """用户名或密码不正确。"""


@dataclass(frozen=True)
class UserRecord:
    user_id: str
    username: str
    password_salt: bytes
    password_hash: bytes
    is_vip: bool = False
    display_name: str = ""
    bio: str = ""
    avatar_type: str = "preset"
    avatar_key: str = "avatar_1"
    avatar_data: str = ""
    account_number: str = ""


class UserService:
    """提供注册和登录验证。传入 Database 时使用持久化存储。"""

    def __init__(self, db: Database | None = None) -> None:
        # 默认内存数据库便于单元测试；服务端显式传入文件数据库。
        self.db = db or Database(":memory:")

    def register(self, username: str, password: str, *, display_name: str | None = None) -> UserRecord:
        if display_name is not None:
            if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 24:
                raise ValueError("昵称长度应为 1～24 个字符")
            username = 'acct_' + uuid.uuid4().hex[:16]
        self._validate_credentials(username, password)
        username = username.strip()
        if self.db.get_user_by_username(username) is not None:
            raise UserAlreadyExistsError('用户名已存在')
        salt = secrets.token_bytes(16)
        password_hash = self._hash_password(password, salt)
        try:
            record = self.db.create_user(
                username=username,
                password_salt=salt.hex(),
                password_hash=password_hash.hex(),
            )
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise UserAlreadyExistsError("用户名已存在") from exc
            raise
        if display_name is not None:
            self.db.update_user_profile(record['user_id'], display_name=display_name.strip(), bio='',
                                        avatar_type='preset', avatar_key='avatar_1', avatar_data='')
        return UserRecord(
            user_id=record["user_id"],
            username=record["username"],
            password_salt=salt,
            password_hash=password_hash,
            is_vip=self._vip_for_login(record),
            display_name=display_name.strip() if display_name is not None else record["username"],
            bio="",
            avatar_type="preset",
            avatar_key="avatar_1",
            avatar_data="",
            account_number=record['account_number'],
        )

    def authenticate(self, username: str, password: str) -> UserRecord:
        if not isinstance(username, str) or not username.strip().isascii() or not username.strip().isdecimal():
            raise InvalidCredentialsError('请使用数字账号和密码登录')
        self._validate_credentials(username, password)
        row = self.db.get_user_by_account_number(username.strip())
        if row is None:
            raise InvalidCredentialsError("账号或密码错误")
        salt = bytes.fromhex(row["password_salt"])
        expected = bytes.fromhex(row["password_hash"])
        candidate = self._hash_password(password, salt)
        if not hmac.compare_digest(candidate, expected):
            raise InvalidCredentialsError("账号或密码错误")
        return UserRecord(
            user_id=row["user_id"],
            username=row["username"],
            password_salt=salt,
            password_hash=expected,
            is_vip=self._vip_for_login(row),
            display_name=row.get("display_name") or row["username"],
            bio=row.get("bio") or "",
            avatar_type=row.get("avatar_type") or "preset",
            avatar_key=row.get("avatar_key") or "avatar_1",
            avatar_data=row.get("avatar_data") or "",
            account_number=row['account_number'],
        )

    def _vip_for_login(self, row: dict) -> bool:
        """VIP 名单（CHATROOM_VIP_NAMES）在登录时生效，便于演示与测试。

        VIP 标记最终仍以数据库为准：环境变量只是“自动开通”，
        业务代码判断权限时一律重新读库（见 MessageService._resolve_style）。
        """
        names = {
            name.strip()
            for name in os.getenv("CHATROOM_VIP_NAMES", "").split(",")
            if name.strip()
        }
        if (row.get("username") in names or row.get('account_number') in names) and not row.get("is_vip"):
            self.db.set_vip(row["user_id"], True)
            return True
        return bool(row.get("is_vip"))

    @staticmethod
    def _validate_credentials(username: str, password: str) -> None:
        if not isinstance(username, str) or not (2 <= len(username.strip()) <= 24):
            raise ValueError("用户名长度应为 2～24 个字符")
        normalized = username.strip()
        if any(ch.isspace() for ch in normalized) or not all(
            ch.isalnum() or ch in "_.-" for ch in normalized
        ):
            raise ValueError("用户名只能包含字母、数字、汉字、点、下划线和短横线")
        if not isinstance(password, str) or len(password) < 6 or len(password) > 128:
            raise ValueError("密码长度应为 6～128 个字符")

    @staticmethod
    def _hash_password(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            PASSWORD_ITERATIONS,
        )
