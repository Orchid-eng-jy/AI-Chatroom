"""Translate between client actions and the repository's v1 JSON protocol."""
import json
import re
from datetime import datetime, timezone


def target_for(cid):
    prefix, ident = cid.split(":", 1)
    return {"type": {"dm": "user", "group": "group"}[prefix], "id": ident}


def style_of(value):
    """库里的 style 是 JSON 字符串，协议里是对象；统一成对象或 None。"""
    if not value:
        return None
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def packet_for(item):
    kind = item["type"]
    payload = dict(item["data"])
    if kind == 'login':
        payload['account_number'] = payload.pop('username', payload.get('account_number', ''))
    cid = payload.pop("conversation_id", None)
    packet = {"version": 1, "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
              "request_id": item["request_id"], "payload": payload}
    if cid is not None:
        packet["target"] = target_for(cid)
    if kind == "chat_send":
        if payload.get('anonymous') is True:
            payload.pop('style', None)
        packet["type"] = "chat.private" if packet["target"]["type"] == "user" else "chat.send"
    elif kind == "agent_request":
        text = payload["content"]
        lower = text.casefold()
        payload["command"] = ('summarize' if any(word in lower for word in ('总结', 'summar', '要約', '요약', 'итоги'))
                              else 'todo' if any(word in lower for word in ('待办', 'action items', 'タスクを抽出', '할 일', 'выделить задачи')) else 'ask')
        payload["content"] = text if re.match(r"^\s*@agent\b", text, re.IGNORECASE) else "@Agent " + text
        packet["type"] = "agent.request"
    elif kind == "recall":
        packet["type"] = "chat.recall"
    else:
        packet["type"] = {"login": "auth.login", "register": "auth.register", "history": "chat.history",
                          "history_search": "chat.history",
                          "search_all": "chat.search",
                          "groups": "group.list", "members": "group.members", "people": "user.list", "lookup": "user.lookup",
                          "reply_suggest": "reply.suggest",
                          "friends": "friend.list", "friend_request": "friend.request",
                          "group_create": "group.create", "group_join": "group.join",
                          "group_invite": "group.invite", "group_invite_respond": "group.invite.respond",
                          "friend_respond": "friend.respond", "notifications": "notification.list",
                          "notification_read": "notification.read",
                          "receipt": "chat.private.received",
                          "profile_get": "user.profile.get",
                          "profile_update": "user.profile.update"}[kind]
    return packet


def user_info(row):
    return {
        "id": row["user_id"],
        "name": row.get("display_name") or row["username"],
        "username": row["username"],
        "account_number": row.get('account_number', ''),
        "bio": row.get("bio") or "",
        "avatar_type": row.get("avatar_type") or "preset",
        "avatar_key": row.get("avatar_key") or "avatar_1",
        "avatar_data": row.get("avatar_data") or "",
        "online": row.get("online", True),
        "vip": bool(row.get("vip") or row.get("is_vip")),
    }


def local_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().isoformat(timespec="seconds")


def history_message(row, own_id, cid):
    if row["conversation_type"] == "group":
        expected = "group:" + row["group_id"]
    elif row["conversation_type"] == "private" and own_id in (row["sender_id"], row["target_user_id"]):
        peer = row["target_user_id"] if row["sender_id"] == own_id else row["sender_id"]
        expected = "dm:" + peer
    else:
        raise ValueError("历史记录会话类型或参与者无效")
    if expected != cid:
        raise ValueError("历史记录与请求的会话不符")
    sender_name = (
        row.get("anonymous_name") or "未命名"
        if row["message_type"] == "anonymous"
        else row.get("sender_display_name") or row["sender_username"]
    )
    recalled = bool(row.get("is_recalled", 0))
    return dict(message_id=row["message_id"], conversation_id=cid, content=row["content"],
                client_request_id=row.get("client_request_id") if row["sender_id"] == own_id else None,
                timestamp=local_time(row["created_at"]), sender_id=row["sender_id"],
                sender_name=sender_name, kind="recalled" if recalled else row["message_type"],
                style=style_of(row["style"] if "style" in row.keys() else None) if row['message_type'] != 'anonymous' else None,
                is_recalled=recalled, recalled_at=row.get("recalled_at"),
                sender_bio=(row.get("sender_bio") or "") if row["message_type"] != "anonymous" and not recalled else "",
                sender_avatar_type=(row.get("sender_avatar_type") or "preset") if row["message_type"] != "anonymous" and not recalled else "preset",
                sender_avatar_key=(row.get("sender_avatar_key") or "avatar_1") if row["message_type"] != "anonymous" and not recalled else "anonymous",
                sender_avatar_data=(row.get("sender_avatar_data") or "") if row["message_type"] != "anonymous" and not recalled else "",
                status="accepted" if row["sender_id"] == own_id else "")
