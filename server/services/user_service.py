import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass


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
    display_name: str = ""
    bio: str = ""
    avatar_type: str = "preset"
    avatar_key: str = "avatar_1"
    avatar_data: str = ""


class UserService:
    """提供临时内存用户存储，后续可替换为数据库实现。"""

    def __init__(self) -> None:
        self._users: dict[str, UserRecord] = {}

    def register(self, username: str, password: str) -> UserRecord:
        self._validate_credentials(username, password)

        if username in self._users:
            raise UserAlreadyExistsError("用户名已存在")

        salt = secrets.token_bytes(16)
        record = UserRecord(
            user_id=f"u_{uuid.uuid4().hex}",
            username=username,
            password_salt=salt,
            password_hash=self._hash_password(password, salt),
            display_name=username,
        )
        self._users[username] = record
        return record

    def authenticate(self, username: str, password: str) -> UserRecord:
        self._validate_credentials(username, password)
        record = self._users.get(username)
        if record is None:
            raise InvalidCredentialsError("用户名或密码错误")

        password_hash = self._hash_password(password, record.password_salt)
        if not hmac.compare_digest(password_hash, record.password_hash):
            raise InvalidCredentialsError("用户名或密码错误")

        return record

    @staticmethod
    def _validate_credentials(username: str, password: str) -> None:
        if not isinstance(username, str) or not username.strip():
            raise ValueError("用户名不能为空")
        if not isinstance(password, str) or len(password) < 6:
            raise ValueError("密码长度不能少于 6 位")

    @staticmethod
    def _hash_password(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            PASSWORD_ITERATIONS,
        )