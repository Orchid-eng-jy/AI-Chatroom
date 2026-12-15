"""重置某个账号的密码（M2 运维工具）。

用法（仓库根目录）：
    python tools/reset_password.py 123                 # 交互输入新密码
    python tools/reset_password.py 123 -p 123456       # 直接指定
    python tools/reset_password.py --list              # 列出账号

数据库位置与服务器一致（默认 data/chatroom.db，可用 CHATROOM_DB_PATH 覆盖）。
重置后无需重启服务器，下次登录生效；哈希算法与 UserService 一致（PBKDF2-SHA256 / 120000 次 / 16 字节盐）。
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import pathlib
import secrets
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from member_b.database import Database  # noqa: E402
from member_b.user_service import PASSWORD_ITERATIONS  # noqa: E402


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)


def main() -> int:
    parser = argparse.ArgumentParser(description="重置聊天室账号密码")
    parser.add_argument("username", nargs="?", help="用户名")
    parser.add_argument("-p", "--password", help="新密码（6~128 位；不传则交互输入）")
    parser.add_argument("--list", action="store_true", help="列出账号")
    args = parser.parse_args()

    db = Database()
    try:
        if args.list:
            for user in db.list_users():
                print(f"{'VIP ' if user['is_vip'] else '    '} {user['username']}")
            return 0

        if not args.username:
            parser.error("需要用户名，或使用 --list")

        user = db.get_user_by_username(args.username.strip())
        if user is None:
            print(f"用户不存在: {args.username}")
            return 1

        password = args.password or getpass.getpass("新密码: ")
        if not 6 <= len(password) <= 128:
            print("密码长度需要 6~128 个字符")
            return 1
        if not args.password:
            confirm = getpass.getpass("再输一次: ")
            if confirm != password:
                print("两次输入不一致")
                return 1

        salt = secrets.token_bytes(16)
        with db.connection() as conn:
            conn.execute(
                "UPDATE users SET password_salt = ?, password_hash = ? WHERE user_id = ?",
                (salt.hex(), hash_password(password, salt).hex(), user["user_id"]),
            )
        print(f"{user['username']} 的密码已重置，可以直接用新密码登录")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
