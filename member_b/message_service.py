"""聊天消息与群组业务服务（M2），通过 Database 完成消息持久化（M4）。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from server.connection_manager import ConnectionManager
from server.protocol.framing import MAX_MESSAGE_SIZE
from server.styles import VipRequired, is_vip, normalize_style
from member_b.database import Database


MESSAGE_RECALL_WINDOW_SECONDS = 120
RECALLED_MESSAGE_TEXT = "该消息已撤回"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class MessageService:
    def __init__(
        self,
        db: Database,
        connection_manager: ConnectionManager,
        agent_service: Any | None = None,
    ) -> None:
        self.db = db
        self.connection_manager = connection_manager
        # M5/M6：Agent 作为独立服务注入，未接入时为 None（保持旧行为）。
        self.agent_service = agent_service
        from server.agent.reply import ReplyService
        self.reply_service = ReplyService(db, connection_manager, agent_service)
        from member_b.social_service import SocialService
        self.social_service = SocialService(db, connection_manager, self._response)

    @staticmethod
    def _response(request: dict[str, Any], message_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "version": 1,
            "type": message_type,
            "request_id": request.get("request_id"),
            "timestamp": utc_now(),
            "payload": payload,
        }

    @staticmethod
    def _validate_content(payload: dict[str, Any]) -> str:
        content = payload.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("消息内容不能为空")
        if len(content) > 5000:
            raise ValueError("消息内容不能超过 5000 个字符")
        return content.strip()

    # ---- M7：VIP 消息样式 ----
    def _resolve_style(self, session: Any, payload: dict[str, Any]) -> tuple[dict[str, str] | None, str | None]:
        """返回 (给客户端的样式字典, 落库用的 JSON)。

        权限只看库里的 is_vip，不看客户端声明；非 VIP 直接拒绝而不是静默丢弃，
        否则客户端会以为样式生效（取舍见 docs/m7-vip-style.md）。
        """
        raw = payload.get("style")
        if raw is None:
            return None, None
        if not is_vip(self.db.get_user_by_id(session.user_id)):
            raise VipRequired("彩色字体与消息样式是 VIP 专属功能")
        style = normalize_style(raw)
        if style is None:
            return None, None
        return style, json.dumps(style, ensure_ascii=False, sort_keys=True)

    async def handle_message(self, session: Any, message: dict[str, Any]) -> dict[str, Any] | None:
        """处理已登录用户的业务消息。

        返回值是需要由当前连接发送的响应；群聊时会直接广播 chat.broadcast，
        因而返回 None，避免重复响应。
        """
        message_type = message.get("type")
        payload = message.get("payload")
        if not isinstance(payload, dict):
            return self._error(message, "INVALID_MESSAGE", "payload 必须是 JSON 对象")

        try:
            if message_type in ('friend.list', 'friend.request', 'friend.respond',
                                'notification.list', 'notification.read', 'group.invite', 'group.invite.respond'):
                return await self.social_service.handle(session, message)
            if message_type == 'reply.suggest':
                return await self.reply_service.handle(session, message)
            if message_type == "user.lookup":
                name = payload.get('account_number', payload.get("username"))
                if not isinstance(name, str) or not 2 <= len(name.strip()) <= 24:
                    raise ValueError('请输入对方的数字账号')
                if not name.strip().isascii() or not name.strip().isdecimal():
                    raise ValueError('请输入对方的数字账号')
                user = self.db.get_user_by_account_number(name.strip())
                if not user:
                    return self._error(message, "TARGET_NOT_FOUND", "未找到这个账号")
                if user["user_id"] == session.user_id:
                    raise ValueError("不能与自己私聊")
                return self._response(message, "user.lookup", {
                    "user_id": user["user_id"],
                    "username": user["username"],
                    "account_number": user.get('account_number', ''),
                    "display_name": user.get("display_name") or user["username"],
                    "bio": user.get("bio") or "",
                    "avatar_type": user.get("avatar_type") or "preset",
                    "avatar_key": user.get("avatar_key") or "avatar_1",
                    "avatar_data": user.get("avatar_data") or "",
                })

            if message_type == "chat.private.received":
                mid = payload.get("message_id")
                if not isinstance(mid, str) or not mid:
                    raise ValueError("缺少私信编号")
                self.db.confirm_private(session.user_id, mid)
                return None

            if message_type == "user.list":
                users = await self.connection_manager.get_online_users()
                profile_users = []
                for user in users:
                    profile = self.db.get_user_by_id(user["user_id"])
                    profile_users.append({
                        **user,
                        "account_number": profile.get('account_number', '') if profile else '',
                        "display_name": profile.get("display_name") if profile else user["username"],
                        "bio": profile.get("bio") if profile else "",
                        "avatar_type": profile.get("avatar_type") if profile else "preset",
                        "avatar_key": profile.get("avatar_key") if profile else "avatar_1",
                        "avatar_data": profile.get("avatar_data") if profile else "",
                        "online": True,
                    })
                return self._response(message, "user.list", {
                    "users": profile_users,
                    "private_contacts": [dict(peer, **{
                        key: profile.get(key, '') for key in ('account_number', 'display_name', 'bio', 'avatar_type', 'avatar_key')
                    }, avatar_pending=profile.get('avatar_type') == 'upload')
                        for peer in self.db.list_private_contacts(session.user_id)
                        if (profile := self.db.get_user_by_id(peer['user_id']))],
                })

            if message_type == "user.profile.get":
                target_user_id = payload.get("user_id") or session.user_id
                if not isinstance(target_user_id, str) or not target_user_id:
                    raise ValueError("用户 ID 无效")
                profile = self.db.get_user_by_id(target_user_id)
                if profile is None:
                    return self._error(message, "TARGET_NOT_FOUND", "用户不存在")
                return self._response(message, "user.profile", {
                    "user_id": profile["user_id"],
                    "username": profile["username"],
                    "account_number": profile.get('account_number', ''),
                    "display_name": profile["display_name"],
                    "bio": profile["bio"],
                    "avatar_type": profile["avatar_type"],
                    "avatar_key": profile["avatar_key"],
                    "avatar_data": profile["avatar_data"],
                    "own": target_user_id == session.user_id,
                })

            if message_type == "user.profile.update":
                display_name = payload.get("display_name")
                bio = payload.get("bio")
                avatar_type = payload.get("avatar_type")
                avatar_key = payload.get("avatar_key", "")
                avatar_data = payload.get("avatar_data", "")
                if not isinstance(display_name, str):
                    raise ValueError("昵称必须是字符串")
                if not isinstance(bio, str):
                    raise ValueError("简介必须是字符串")
                profile = self.db.update_user_profile(
                    session.user_id,
                    display_name=display_name,
                    bio=bio,
                    avatar_type=avatar_type,
                    avatar_key=avatar_key,
                    avatar_data=avatar_data,
                )
                return self._response(message, "system.success", {
                    "action": "profile.update",
                    "user": {
                        "user_id": profile["user_id"],
                        "username": profile["username"],
                        "account_number": profile.get('account_number', ''),
                        "display_name": profile["display_name"],
                        "bio": profile["bio"],
                        "avatar_type": profile["avatar_type"],
                        "avatar_key": profile["avatar_key"],
                        "avatar_data": profile["avatar_data"],
                    },
                })

            if message_type == "chat.send":
                return await self._send_group_message(session, message, payload)

            if message_type == "chat.private":
                return await self._send_private_message(session, message, payload)

            if message_type == "chat.recall":
                return await self._recall_message(session, message, payload)

            if message_type == "chat.history":
                return self._get_history(session, message, payload)

            if message_type == 'chat.search':
                from .search import search_messages
                rows = search_messages(self.db, session.user_id, payload.get('keyword'), payload.get('limit', 60))
                selected, size = [], 512
                for row in rows:
                    size += len(json.dumps(row, ensure_ascii=False).encode('utf-8')) + 2
                    if size > MAX_MESSAGE_SIZE - 4096:
                        break
                    selected.append(row)
                return self._response(message, 'chat.search', {'messages': selected, 'has_more': len(selected) < len(rows)})

            if message_type == "group.create":
                name = payload.get("name")
                if not isinstance(name, str) or not (2 <= len(name.strip()) <= 40):
                    raise ValueError("群名称长度应为 2～40 个字符")
                group = self.db.create_group(name.strip(), session.user_id)
                self.db.notify_group(group['group_id'], 'created', session.user_id, [session.user_id])
                return self._response(message, "system.success", {
                    "action": "group.create", "group": group
                })

            if message_type == "group.join":
                group_id = self._target_id(message, payload, expected_type="group")
                if not self.db.get_group(group_id):
                    return self._error(message, "TARGET_NOT_FOUND", "群组不存在")
                added = self.db.add_group_member(group_id, session.user_id)
                if added:
                    recipients = self.db.list_group_member_ids(group_id)
                    self.db.notify_group(group_id, 'joined', session.user_id, recipients)
                    await self.social_service.changed(uid for uid in recipients if uid != session.user_id)
                return self._response(message, "system.success", {
                    "action": "group.join", "group_id": group_id,
                    "message": "加入群组成功" if added else "你已经是群成员",
                })

            if message_type == "group.list":
                groups = self.db.list_user_groups(session.user_id)
                # Only display metadata for the caller's own groups. Full avatar blobs are
                # fetched with the existing profile API, keeping this frame bounded.
                for group in groups:
                    member_ids = self.db.list_group_member_ids(group['group_id'])
                    group['avatar_member_ids'] = member_ids[:9]
                    group['member_count'] = len(member_ids)
                return self._response(message, "group.list", {
                    "groups": groups
                })

            if message_type == 'group.members':
                group_id = self._target_id(message, payload, expected_type='group')
                if not self.db.is_group_member(group_id, session.user_id):
                    raise PermissionError('只有群成员可以查看成员列表')
                offset = payload.get('offset', 0)
                if type(offset) is not int or offset < 0:
                    raise ValueError('成员列表起始位置无效')
                ids = [uid for uid in self.db.list_group_member_ids(group_id) if uid != 'u_agent']
                online = {row['user_id'] for row in await self.connection_manager.get_online_users()}
                members = []
                for uid in ids[offset:offset + 200]:
                    profile = self.db.get_user_by_id(uid)
                    if profile:
                        # Uploaded images are obtained separately through user.profile.get;
                        # even large groups stay well below the protocol frame limit.
                        members.append({key: profile.get(key, '') for key in (
                            'user_id', 'username', 'account_number', 'display_name', 'avatar_type', 'avatar_key')})
                        members[-1].update(online=uid in online)
                next_offset = offset + 200 if offset + 200 < len(ids) else None
                return self._response(message, 'group.members', dict(
                    group_id=group_id, members=members, total=len(ids), next_offset=next_offset,
                    agent={'user_id': 'u_agent', 'username': 'Agent', 'display_name': 'Agent',
                           'online': self.agent_service is not None}))

            if message_type == "agent.request":
                if self.agent_service is None:
                    return self._error(message, "UNSUPPORTED_TYPE", "Agent 模块尚未接入")
                # 解析、鉴权、任务调度与响应投递都在 AgentService 内完成。
                return await self.agent_service.handle_request(session, message)

            return self._error(
                message,
                "UNSUPPORTED_TYPE",
                f"不支持的消息类型: {message_type}",
            )
        except VipRequired as exc:
            return self._error(message, "VIP_REQUIRED", str(exc))
        except PermissionError as exc:
            return self._error(message, "PERMISSION_DENIED", str(exc))
        except (ValueError, TypeError, KeyError) as exc:
            return self._error(message, "INVALID_MESSAGE", str(exc))
        except Exception:
            return self._error(message, "INTERNAL_ERROR", "服务器内部错误")

    async def _send_group_message(
        self, session: Any, message: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        target = message.get("target") or payload.get("target")
        if not isinstance(target, dict) or target.get("type") != "group":
            raise ValueError("chat.send 的 target.type 必须为 group")
        group_id = target.get("id")
        if not isinstance(group_id, str) or not group_id:
            raise ValueError("群聊 target.id 不能为空")
        group = self.db.get_group(group_id)
        if group is None:
            return self._error(message, "TARGET_NOT_FOUND", "目标群组不存在")
        if not self.db.is_group_member(group_id, session.user_id):
            raise PermissionError("你不是该群组成员")

        content = self._validate_content(payload)
        anonymous = payload.get("anonymous", False)
        if not isinstance(anonymous, bool):
            raise ValueError("anonymous 必须是布尔值")
        # Anonymous messages always use the same plain style, including old clients
        # resending a styled offline draft. Do not disclose VIP eligibility here.
        style, style_json = (None, None) if anonymous else self._resolve_style(session, payload)
        message_type = "anonymous" if anonymous else "text"
        anonymous_name = (
            self.db.assign_anonymous_name(group_id, session.user_id)
            if anonymous
            else None
        )
        saved = self.db.insert_group_message(
            session.user_id,
            group_id,
            content,
            message_type=message_type,
            request_id=message.get("request_id"),
            style=style_json,
            anonymous_name=anonymous_name,
        )
        if saved.get("is_recalled"):
            return self._error(message, "MESSAGE_RECALLED", "该消息已撤回，不能再次发送")
        body: dict[str, Any] = {
            "content": content,
            "message_id": saved["message_id"],
            "created_at": saved["created_at"],
        }
        if style:
            body["style"] = style
        packet = self._response(message, "chat.broadcast", body)
        display_name = (
            (saved.get("anonymous_name") or anonymous_name)
            if anonymous
            else session.username
        )
        sender_profile = None if anonymous else self.db.get_user_by_id(session.user_id)
        if sender_profile:
            display_name = sender_profile["display_name"]
        packet["sender"] = {
            "user_id": session.user_id,
            "username": display_name,
        }
        if sender_profile:
            packet["sender"].update({
                "display_name": sender_profile["display_name"],
                "bio": sender_profile["bio"],
                "avatar_type": sender_profile["avatar_type"],
                "avatar_key": sender_profile["avatar_key"],
                "avatar_data": sender_profile["avatar_data"],
            })
        packet["payload"]["kind"] = message_type
        packet["target"] = {"type": "group", "id": group_id}
        if saved.get("duplicate"):
            return packet
        member_ids = self.db.list_group_member_ids(group_id)
        await asyncio.gather(*(
            self.connection_manager.send_to_user(user_id, packet)
            for user_id in member_ids
        ))
        return None

    async def _send_private_message(
        self, session: Any, message: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        target = message.get("target") or payload.get("target")
        if not isinstance(target, dict) or target.get("type") != "user":
            raise ValueError("chat.private 的 target.type 必须为 user")
        target_user_id = target.get("id")
        if not isinstance(target_user_id, str) or not target_user_id:
            raise ValueError("私聊 target.id 不能为空")
        recipient = self.db.get_user_by_id(target_user_id)
        if recipient is None:
            return self._error(message, "TARGET_NOT_FOUND", "目标用户不存在")
        if target_user_id == session.user_id:
            raise ValueError("不能给自己发送私聊消息")
        content = self._validate_content(payload)
        style, style_json = self._resolve_style(session, payload)
        saved = self.db.insert_private_message(session.user_id, target_user_id, content,
                                               queue_delivery=True, request_id=message["request_id"],
                                               style=style_json)
        if saved.get("is_recalled"):
            return self._error(message, "MESSAGE_RECALLED", "该消息已撤回，不能再次投递")
        if saved.get("duplicate"):
            delivered = not saved["awaiting_receipt"]
        else:
            profile = self.db.get_user_by_id(session.user_id)
            packet = self._private_packet(saved, session.username, message["request_id"], profile)
            delivered = await self.connection_manager.send_to_user(target_user_id, packet)
        return self._response(message, "system.success", {
            "action": "chat.private", "message_id": saved["message_id"],
            "delivery": "sent" if delivered else "queued",
            **({"style": style} if style else {}),
        })

    async def _recall_message(
        self, session: Any, message: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        message_id = payload.get("message_id")
        try:
            recalled = self.db.recall_message(
                message_id,
                session.user_id,
                window_seconds=MESSAGE_RECALL_WINDOW_SECONDS,
            )
        except LookupError as exc:
            return self._error(message, "MESSAGE_NOT_FOUND", str(exc))
        except TimeoutError as exc:
            return self._error(message, "RECALL_EXPIRED", str(exc))
        except ValueError as exc:
            return self._error(message, "MESSAGE_NOT_RECALLABLE", str(exc))

        sender_name = (
            recalled.get("anonymous_name")
            if recalled.get("message_type") == "anonymous"
            else session.username
        )
        if recalled["conversation_type"] == "group":
            target = {"type": "group", "id": recalled["group_id"]}
            recipients = set(self.db.list_group_member_ids(recalled["group_id"]))
            # A sender who has since left the group should still see their own
            # successful recall update on the active connection.
            recipients.add(session.user_id)
        else:
            target = {"type": "user", "id": recalled["target_user_id"]}
            recipients = {recalled["sender_id"], recalled["target_user_id"]}

        event = {
            "version": 1,
            "type": "chat.recalled",
            "request_id": message.get("request_id"),
            "timestamp": recalled["recalled_at"],
            "sender": {
                "user_id": recalled["sender_id"],
                "username": sender_name or session.username,
            },
            "target": target,
            "payload": {
                "message_id": recalled["message_id"],
                "content": RECALLED_MESSAGE_TEXT,
                "created_at": recalled["created_at"],
                "recalled_at": recalled["recalled_at"],
            },
        }
        await asyncio.gather(*(
            self.connection_manager.send_to_user(user_id, event)
            for user_id in recipients
        ))
        return self._response(message, "system.success", {
            "action": "chat.recall",
            "message_id": recalled["message_id"],
            "recalled_at": recalled["recalled_at"],
            "already_recalled": bool(recalled.get("already_recalled")),
        })

    @staticmethod
    def _private_packet(row, sender_name, request_id, profile=None):
        style = _style_of(row)
        sender_profile = {
            "user_id": row["sender_id"],
            "username": sender_name,
        }
        if profile:
            sender_profile.update({
                "username": profile["display_name"],
                "display_name": profile["display_name"],
                "bio": profile["bio"],
                "avatar_type": profile["avatar_type"],
                "avatar_key": profile["avatar_key"],
                "avatar_data": profile["avatar_data"],
            })
        payload: dict[str, Any] = {"content": row["content"], "message_id": row["message_id"],
                                   "created_at": row["created_at"], "receipt_requested": True}
        if style:
            payload["style"] = style
        return {"version": 1, "type": "chat.private", "request_id": request_id, "timestamp": row["created_at"],
                "sender": sender_profile,
                "target": {"type": "user", "id": row["target_user_id"]},
                "payload": payload}

    async def replay_private(self, session) -> None:
        after_seq = 0
        while rows := self.db.pending_private(session.user_id, after_seq):
            for row in rows:
                profile = self.db.get_user_by_id(row["sender_id"])
                await session.send(self._private_packet(row, row["sender_name"], row["message_id"], profile))
            after_seq = rows[-1]["seq"]

    def _get_history(
        self, session: Any, message: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        target = message.get("target") or payload.get("target")
        if not isinstance(target, dict):
            raise ValueError("查询历史消息时必须提供 target")
        limit = payload.get("limit", 100)
        if not isinstance(limit, int):
            raise ValueError("limit 必须是整数")
        filters = {
            "limit": max(1, min(limit, 500)),
            "start_time": payload.get("start_time"),
            "end_time": payload.get("end_time"),
            "keyword": payload.get("keyword"),
        }
        if target.get("type") == "user":
            peer_id = target.get("id")
            if not isinstance(peer_id, str) or not self.db.get_user_by_id(peer_id):
                raise ValueError("私聊对象不存在")
            if peer_id == session.user_id:
                raise ValueError("不能查询自我私聊记录")
            records = self.db.get_private_history(session.user_id, peer_id, **filters)
        elif target.get("type") == "group":
            group_id = target.get("id")
            if not isinstance(group_id, str) or not self.db.is_group_member(group_id, session.user_id):
                raise PermissionError("无权查看该群聊历史记录")
            records = self.db.get_group_history(group_id, **filters)
        else:
            raise ValueError("target.type 只能是 user 或 group")
        # style 在库里是 JSON 字符串，对外的报文统一成对象，避免客户端两套解析
        items = []
        for row in records:
            item = dict(row)
            if item.get('message_type') == 'anonymous':
                item['style'] = None
            elif item.get("style"):
                item["style"] = _style_of(item)
            items.append(item)
        response = self._response(message, "chat.history", {"messages": [], "has_more": False})
        # UTF-8 messages can exceed a frame even when the record count is within 500.
        size = len(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        selected = []
        for row in reversed(items):
            row_size = len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
            if size + row_size > MAX_MESSAGE_SIZE:
                break
            selected.append(row)
            size += row_size
        response["payload"] = {"messages": list(reversed(selected)), "has_more": len(selected) < len(items)}
        return response

    @staticmethod
    def _target_id(
        message: dict[str, Any], payload: dict[str, Any], expected_type: str
    ) -> str:
        target = message.get("target") or payload.get("target")
        if not isinstance(target, dict) or target.get("type") != expected_type:
            raise ValueError(f"target.type 必须为 {expected_type}")
        target_id = target.get("id")
        if not isinstance(target_id, str) or not target_id:
            raise ValueError("target.id 不能为空")
        return target_id

    def _error(self, message: dict[str, Any], code: str, text: str) -> dict[str, Any]:
        return self._response(message, "system.error", {"code": code, "message": text})


def _style_of(row: Any) -> dict[str, str] | None:
    """把库里的 style 列（JSON 字符串）还原成字典；兼容 dict 与 sqlite3.Row。"""
    try:
        raw = row["style"]
    except (KeyError, IndexError, TypeError):
        return None
    if not raw:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None
