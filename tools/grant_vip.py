"""开通/取消 VIP（M7）。

用法（仓库根目录）：
    python tools/grant_vip.py --list
    python tools/grant_vip.py alice
    python tools/grant_vip.py alice --revoke

数据库位置与服务器一致，默认 data/chatroom.db，可用 CHATROOM_DB_PATH 覆盖。
修改后无需重启服务器：权限判断在每次发送消息时重新读库。
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from member_b.database import Database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="开通或取消聊天室 VIP")
    parser.add_argument("username", nargs="?", help="数字账号或原用户名")
    parser.add_argument("--revoke", action="store_true", help="取消 VIP")
    parser.add_argument("--list", action="store_true", help="列出所有用户与 VIP 状态")
    args = parser.parse_args()

    db = Database()
    try:
        if args.list:
            for user in db.list_users():
                print(f"{'VIP ' if user['is_vip'] else '    '} {user['account_number']}  "
                      f"{user.get('display_name') or user['username']}  ({user['username']})")
            return 0

        if not args.username:
            parser.error("需要数字账号或原用户名，或使用 --list")

        user = db.get_user_by_username(args.username.strip())
        if user is None:
            print(f"用户不存在: {args.username}")
            return 1
        db.set_vip(user["user_id"], not args.revoke)
        print(f"{args.username} 现在是 {'VIP' if not args.revoke else '普通用户'}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
