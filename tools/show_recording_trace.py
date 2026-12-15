"""供录屏者手动运行的只读查询：不启动服务、不调用模型、不创建任务。

仓库根目录运行：
    python tools/show_recording_trace.py --marker REC-DEMO-1205-A
    python tools/show_recording_trace.py --db data/recording.db --task-id task_xxx

数据库默认使用 CHATROOM_DB_PATH，未设置时为 data/chatroom.db。
通过 SQLite mode=ro 打开现有数据库；不导入会初始化数据库的业务模块。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys


def show(label, value):
    print(f"\n{label}")
    print(json.dumps(value, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=os.getenv("CHATROOM_DB_PATH", "data/chatroom.db"))
    parser.add_argument("--marker", default="REC-DEMO-1205-A")
    parser.add_argument("--task-id", help="指定服务端日志中的精确 task_id")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    path = Path(args.db).expanduser().resolve()
    if not path.is_file():
        parser.error(f"数据库不存在：{path}；请用 --db 指向正在演示的服务端数据库。")
    if not args.marker.strip():
        parser.error("--marker 不能为空。")
    conn = None
    try:
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        condition = "task_id=?" if args.task_id else "instr(instruction, ?) > 0"
        key = args.task_id or args.marker
        task = conn.execute(
            "SELECT task_id, request_id, requester_name, scope_type, scope_id, "
            "command, instruction, model, status, started_at, finished_at, "
            "tool_call_count, error_code FROM agent_tasks "
            f"WHERE scope_type='group' AND {condition} ORDER BY rowid DESC LIMIT 1",
            (key,),
        ).fetchone()
        print(f"只读数据库：{path}")
        if task is None:
            print("未找到匹配的群聊任务。请先在群内发送带标记的 @Agent 指令，或核对 --db / --task-id。")
            return 1
        show("1. 本次群聊 Agent 任务", dict(task))
        calls = conn.execute(
            "SELECT seq, tool_name, arguments_json, status, duration_ms, "
            "row_count, result_digest, result_preview, error_code "
            "FROM agent_tool_calls WHERE task_id=? ORDER BY seq",
            (task["task_id"],),
        ).fetchall()
        show("2. 同一 task_id 的真实工具调用记录", [dict(row) for row in calls])
        rows = conn.execute(
            "SELECT message_id, sender_id, content, created_at FROM messages "
            "WHERE conversation_type='group' AND group_id=? "
            "AND message_type IN ('text','anonymous') AND is_recalled=0 "
            "AND instr(content, ?) > 0 ORDER BY rowid LIMIT 20",
            (task["scope_id"], args.marker),
        ).fetchall()
        show("3. 同一授权群中带录制标记的真人消息（供人工对照）", [dict(row) for row in rows])
        read_ok = any(
            row["tool_name"] in ("get_chat_history", "search_messages")
            and row["status"] == "ok" for row in calls
        )
        if task["status"] == "completed" and read_ok:
            print("\n核对：任务已完成，且存在成功的真实读取工具调用。请再与本次聊天室回复对照。")
            return 0
        print("\n尚不能判定演示通过：需要任务 completed，并至少有一次读取工具 status=ok。")
        return 2
    except sqlite3.Error as exc:
        print(f"只读查询失败：{exc}。请确认数据库来自当前版本且已完成 Agent 任务。", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
