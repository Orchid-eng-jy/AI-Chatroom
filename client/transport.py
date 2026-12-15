"""Transport workers never call Tk. All notifications go through queues."""
import queue
import socket
import threading
import time
import uuid
from datetime import datetime
from datetime import datetime
from .protocol import Decoder, encode, ProtocolError
from tcp_trace import TcpTrace


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class TcpTransport:
    def __init__(self):
        self.events = queue.Queue(maxsize=2000)
        self.outgoing = queue.Queue(maxsize=256)
        self.stop = threading.Event()
        self.sock = None
        self.threads = []
        self.trace = None

    def emit(self, kind, **data):
        while not self.stop.is_set():
            try:
                self.events.put({"type": kind, "data": data}, timeout=.2)
                return
            except queue.Full:
                continue

    def connect(self, host, port):
        thread = threading.Thread(target=self._receive, args=(host, port), daemon=True)
        self.threads.append(thread)
        thread.start()

    def _receive(self, host, port):
        try:
            sock = socket.create_connection((host, port), timeout=5)
            self.sock = sock
            if self.stop.is_set():
                sock.close()
                return
            sock.settimeout(1)
            self.trace = TcpTrace("客户端", sock.getsockname(), sock.getpeername())
            decoder = Decoder(trace=self.trace)
            self.trace.block("连接已建立", ["观测位置   : socket.recv -> Decoder.feed（真实收发）"])
            sender = threading.Thread(target=self._send, daemon=True)
            self.threads.append(sender)
            sender.start()
            self.emit("connected")
            while not self.stop.is_set():
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    decoder.finish()
                    self.emit("disconnected", reason="服务器已关闭连接")
                    break
                for message in decoder.feed(chunk):
                    while not self.stop.is_set():
                        try:
                            self.events.put(message, timeout=.2)
                            break
                        except queue.Full:
                            continue
        except (OSError, ProtocolError) as exc:
            self.emit("disconnected", reason=str(exc))
        finally:
            self.close()

    def _send(self):
        try:
            while not self.stop.is_set():
                try:
                    item = self.outgoing.get(timeout=.2)
                except queue.Empty:
                    continue
                frame = encode(item)
                self.sock.sendall(frame)
                if self.trace is not None:
                    self.trace.sent(frame, item, "sendall()")
        except (OSError, ProtocolError) as exc:
            self.emit("disconnected", reason=f"发送失败：{exc}")
            self.close()

    def send(self, item):
        if self.stop.is_set() or self.sock is None:
            raise ConnectionError("尚未连接服务器")
        try:
            self.outgoing.put_nowait(item)
        except queue.Full as exc:
            raise ConnectionError("待发送队列已满，请稍后重试") from exc

    def close(self):
        self.stop.set()
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()


class DemoTransport:
    """Local UI fixtures and social state; no remote users or real model execution."""
    ANONYMOUS_NAMES = (
        "香菇", "南瓜", "草莓", "蓝莓", "樱桃", "柠檬", "橘子", "桃子",
        "西瓜", "蜜瓜", "葡萄", "芒果", "苹果", "梨子", "菠萝", "椰子",
        "土豆", "番茄", "萝卜", "胡萝卜", "黄瓜", "茄子", "玉米", "青豆",
    )

    def __init__(self, histories=None, social_db=None):
        self.events = queue.Queue()
        self.outgoing = queue.Queue()
        self.stop = threading.Event()
        self.user = {"id": "me", "name": "我", "online": True, 'account_number': '90000001'}
        self.histories = histories if histories is not None else {}
        self.agent_available = True
        self.thread = None
        self.anonymous_assignments = {}
        from member_b.database import Database
        self.social_db = social_db or Database(':memory:')
        if social_db is None:
            for index, (uid, name) in enumerate((('me', '我'), ('lin', '林同学'), ('chen', '陈同学'), ('zhou', '周同学'))):
                self.social_db.create_user(name, 'demo', 'demo', user_id=uid)
                with self.social_db.connection() as conn:
                    conn.execute('UPDATE users SET account_number=? WHERE user_id=?', (str(90000001 + index), uid))
            for uid in ('lin', 'chen'):
                record = self.social_db.create_friend_request(uid, 'me', '本地演示好友')
                self.social_db.respond_friend_request('me', record['request_id'], True)
            self.social_db.create_friend_request('zhou', 'me', '你好，这是本地演示好友申请。')
            with self.social_db.connection() as conn:
                conn.execute("INSERT INTO groups VALUES ('project','课程设计讨论组','me',0,?)", (stamp(),))
                for uid in ('me', 'lin', 'chen', 'zhou'):
                    conn.execute("INSERT INTO group_members VALUES ('project',?,'member',?)", (uid, stamp()))

    def connect(self, host="", port=0):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _event(self, event_type, request_id="", **data):
        self.events.put({"type": event_type, "request_id": request_id, "data": data})

    def _run(self):
        self._event("connected")
        while not self.stop.is_set():
            try:
                item = self.outgoing.get(timeout=.1)
            except queue.Empty:
                continue
            if self.stop.wait(.18):
                break
            kind, rid, data = item["type"], item["request_id"], item["data"]
            if kind == 'group_create':
                name = data.get('name', '').strip()
                if not 2 <= len(name) <= 40:
                    self._event('error', rid, message='群名称长度应为 2～40 个字符')
                    continue
                group = self.social_db.create_group(name, self.user['id'])
                self.social_db.notify_group(group['group_id'], 'created', self.user['id'], [self.user['id']])
                self.histories['group:' + group['group_id']] = []
                self._event('system.success', rid, action='group.create', group=group)
            elif kind == 'groups':
                self._event('group.list', rid, groups=self.demo_groups())
            elif kind == 'lookup':
                peer = self.social_db.get_user_by_account_number(data.get('account_number', ''))
                if peer and peer['user_id'] != 'me':
                    self._event('user.lookup', rid, **{k: peer[k] for k in ('user_id', 'username', 'display_name', 'account_number')})
                else:
                    self._event('error', rid, message='用户不存在')
            elif kind in ('friends', 'notifications', 'friend_request', 'friend_respond', 'notification_read', 'group_invite', 'group_invite_respond'):
                try:
                    offset = data.get('offset', 0)
                    if kind == 'friends':
                        self._event('friend.list', rid, friends=self.social_db.list_friends('me', offset), next_offset=None)
                    elif kind == 'notifications':
                        self._event('notification.list', rid, notifications=self.social_db.list_notifications('me', offset),
                                    unread_count=self.social_db.unread_notification_count('me'), next_offset=None)
                    else:
                        if kind == 'friend_request':
                            peer = self.social_db.get_user_by_id(data['user_id']) if data.get('user_id') else self.social_db.get_user_by_account_number(data.get('account_number', data.get('username', '')))
                            if not peer:
                                raise ValueError('用户不存在')
                            result = self.social_db.create_friend_request('me', peer['user_id'], data.get('message', ''))
                        elif kind == 'friend_respond':
                            result = self.social_db.respond_friend_request('me', data['friend_request_id'], data['accept'])
                        elif kind == 'group_invite':
                            peer = self.social_db.get_user_by_account_number(data['account_number'])
                            if not peer:
                                raise ValueError('用户不存在')
                            result = self.social_db.create_group_invitation('me', data['group_id'], peer['user_id'])
                        elif kind == 'group_invite_respond':
                            result = self.social_db.respond_group_invitation('me', data['invitation_id'], data['accept'])
                            result['group'] = self.social_db.get_group(result['group_id'])
                        else:
                            self.social_db.read_notification('me', data['notification_id'])
                            result = {'unread_count': self.social_db.unread_notification_count('me')}
                        action = {'friend_request': 'friend.request', 'friend_respond': 'friend.respond', 'notification_read': 'notification.read',
                                  'group_invite': 'group.invite', 'group_invite_respond': 'group.invite.respond'}[kind]
                        self.events.put(dict(type='system.success', request_id=rid, data=dict(action=action, **result)))
                except (ValueError, PermissionError) as exc:
                    self._event('error', rid, message=str(exc))
            elif kind == "register":
                self._event("register_result", rid, ok=True,
                            message="演示注册成功（未创建真实账号）；可直接体验登录。")
            elif kind == "login":
                self.user["name"] = data["username"]
                users = [self.user, {"id": "lin", "name": "林同学", "online": True},
                         {"id": "chen", "name": "陈同学", "online": True},
                         {"id": "zhou", "name": "周同学", "online": False}]
                conversations = [{"id": "group:project", "name": "课程设计讨论组", "kind": "group",
                                  "avatar_member_ids": [u['id'] for u in users]},
                                 {"id": "dm:lin", "name": "林同学", "kind": "private"},
                                 {"id": "dm:chen", "name": "陈同学", "kind": "private"}]
                conversations.extend(dict(id='group:' + group['group_id'], name=group['name'], kind='group',
                    avatar_member_ids=group['avatar_member_ids']) for group in self.demo_groups() if group['group_id'] != 'project')
                self._event("login_result", rid, ok=True, user=dict(self.user),
                            users=users, conversations=conversations)
                if "group:project" in self.histories:
                    continue
                self.histories["group:project"] = [
                    self._message("group:project", "system", "系统", "欢迎来到课程设计讨论组。这是本地演示会话。", "system"),
                    self._message("group:project", "lin", "林同学", "我们先把三个客户端的聊天流程跑通，再接入 Agent。"),
                    self._message("group:project", "chen", "陈同学", "收到。我来整理消息字段和数据库接口，界面可以先用演示数据。"),
                    self._message("group:project", "lin", "林同学", "这里可以切换私聊、查看消息，也可以试试右侧的 Agent 快捷操作。")]
                self.histories["dm:lin"] = [self._message("dm:lin", "lin", "林同学", "你好！这是独立的私聊会话，群里的消息不会出现在这里。")]
                self.histories["dm:chen"] = []
            elif kind == "history":
                self._event("history_result", rid, conversation_id=data["conversation_id"],
                            messages=list(self.histories.get(data["conversation_id"], [])), has_more=False)
            elif kind == 'reply_suggest':
                examples = {'serious': '收到，我会认真确认相关细节，再与你沟通。', 'playful': '收到啦！让我捋一捋，马上接上你的思路～',
                    'teasing': '收到，这就开动脑筋，争取不让脑细胞摸鱼。', 'sarcastic': '收到，看来待办清单又迎来了新朋友。',
                    'humorous': '收到！大脑正在加载，进度条已经开始努力了。', 'literary': '你的话我已收好，待思绪落定，再认真回应。'}
                self._event('reply_suggestion', rid, content=examples.get(data.get('style'), '收到你的消息，我会整理想法后认真回复。'),
                            fallback=True, model='demo-example', style=data.get('style'))
            elif kind == 'members':
                users = [dict(self.user), {'id': 'lin', 'name': '林同学', 'online': True},
                         {'id': 'chen', 'name': '陈同学', 'online': True},
                         {'id': 'zhou', 'name': '周同学', 'online': False}]
                if data['conversation_id'] != 'group:project':
                    from .wire import user_info
                    ids = self.social_db.list_group_member_ids(data['conversation_id'][6:])
                    users = [dict(self.user) if uid == self.user['id'] else {
                        **user_info(self.social_db.get_user_by_id(uid)), 'online': uid in ('me', 'lin', 'chen')}
                        for uid in ids]
                self._event('members_result', rid, conversation_id=data['conversation_id'],
                            members=users, next_offset=None, total=len(users), agent_online=self.agent_available)
            elif kind == "profile_get":
                target_user_id = data.get("user_id")
                profile_data = {
                    "user_id": self.user["id"],
                    "username": self.user["name"],
                    "account_number": self.user.get('account_number', '90000001'),
                    "display_name": self.user.get("display_name", self.user["name"]),
                    "bio": self.user.get("bio", ""),
                    "avatar_type": self.user.get("avatar_type", "preset"),
                    "avatar_key": self.user.get("avatar_key", "avatar_1"),
                    "avatar_data": self.user.get("avatar_data", ""),
                }
                if target_user_id in ("lin", "chen", "zhou"):
                    profile_data = {
                        "user_id": target_user_id,
                        "username": {"lin": "林同学", "chen": "陈同学", "zhou": "周同学"}[target_user_id],
                        "account_number": {'lin': '90000002', 'chen': '90000003', 'zhou': '90000004'}[target_user_id],
                        "display_name": {"lin": "林同学", "chen": "陈同学", "zhou": "周同学"}[target_user_id],
                        "bio": "演示成员简介",
                        "avatar_type": "preset",
                        "avatar_key": {"lin": "avatar_2", "chen": "avatar_3", "zhou": "avatar_5"}[target_user_id],
                        "avatar_data": "",
                    }
                self._event(
                    "user.profile",
                    rid,
                    **profile_data,
                    own=target_user_id in (None, "", self.user["id"]),
                )
            elif kind == "profile_update":
                self.user["display_name"] = data["display_name"]
                self.user["name"] = data["display_name"]
                self.user["bio"] = data["bio"]
                self.user["avatar_type"] = data["avatar_type"]
                self.user["avatar_key"] = data["avatar_key"]
                self.user["avatar_data"] = data["avatar_data"]
                self._event("system.success", rid, action="profile.update",
                            user={**self.user, 'user_id': self.user['id'], 'username': self.user['name']})
            elif kind == "chat_send":
                previous = next((m for m in self.histories.get(data["conversation_id"], [])
                                 if m.get("client_request_id") == rid), None)
                if previous:
                    self._event("ack", rid, message_id=previous["message_id"], status="accepted")
                    continue
                anonymous = bool(data.get("anonymous"))
                msg = self._message(
                    data["conversation_id"],
                    self.user["id"],
                    self.anonymous_name(data["conversation_id"], self.user["id"]) if anonymous else self.user["name"],
                    data["content"],
                    "anonymous" if anonymous else "text",
                )
                msg["client_request_id"] = rid
                msg['style'] = None if anonymous else data.get('style')
                self.histories.setdefault(data["conversation_id"], []).append(msg)
                self._event("ack", rid, message_id=msg["message_id"], status="accepted")
                self._event("message", **msg)
                if self.stop.wait(.45):
                    break
                reply = self._message(data["conversation_id"], "lin", "林同学",
                                      "已收到这条演示消息。真实联调后，这里会显示另一位同学的实际回复。")
                self.histories[data["conversation_id"]].append(reply)
                self._event("message", **reply)
            elif kind == "recall":
                cid = data.get("conversation_id")
                message = next((m for m in self.histories.get(cid, [])
                                if m.get("message_id") == data.get("message_id")), None)
                if message is None:
                    self._event("error", rid, code="MESSAGE_NOT_FOUND", message="消息不存在。")
                    continue
                if message.get("sender_id") != self.user["id"]:
                    self._event("error", rid, code="PERMISSION_DENIED", message="只能撤回自己发送的消息。")
                    continue
                if message.get("kind") not in ("text", "anonymous") or message.get("is_recalled"):
                    self._event("error", rid, code="MESSAGE_NOT_RECALLABLE", message="该消息不能撤回。")
                    continue
                created = datetime.fromisoformat(message["timestamp"].replace("Z", "+00:00"))
                if created.tzinfo is None:
                    created = created.astimezone()
                if (datetime.now(created.tzinfo) - created).total_seconds() > 120:
                    self._event("error", rid, code="RECALL_EXPIRED", message="消息发送已超过 2 分钟，不能撤回。")
                    continue
                recalled_at = stamp()
                message.update(content="该消息已撤回", kind="recalled", is_recalled=True,
                               recalled_at=recalled_at)
                self._event("message_recalled", rid, message_id=message["message_id"],
                            conversation_id=cid, sender_id=message["sender_id"],
                            sender_name=message["sender_name"], timestamp=message["timestamp"],
                            content="该消息已撤回", kind="recalled", is_recalled=True,
                            recalled_at=recalled_at)
                self._event("recall_ack", rid, message_id=message["message_id"])
            elif kind == "agent_request":
                self._event("agent_status", rid, conversation_id=data["conversation_id"], status="running")
                if self.stop.wait(.6):
                    break
                if not self.agent_available:
                    self._event("error", rid, message="演示：Agent 暂不可用，普通聊天仍可继续。")
                    continue
                content = ("【界面演示 · 非真实模型结果】\n\n待办展示示例：\n• 通信组：确认消息格式。\n• 客户端组：完成聊天界面联调。\n• 全组：准备三客户端验收。\n\n负责人和任务为演示样例，未执行工具调用。"
                           if "待办" in data["content"] else
                           "【界面演示 · 非真实模型结果】\n\n讨论摘要展示示例\n先完成基础聊天，再接入 Agent；各模块统一消息格式后进行联调。\n\n这段文字仅用于验证排版。未读取数据库、未调用模型或工具。")
                msg = self._message(data["conversation_id"], "agent", "Agent", content, "agent")
                self.histories.setdefault(data["conversation_id"], []).append(msg)
                self._event("agent_result", rid, **msg)

    def demo_groups(self):
        groups = [dict(group_id='project', name='课程设计讨论组', member_count=4,
                       avatar_member_ids=['me', 'lin', 'chen', 'zhou'])]
        for group in self.social_db.list_user_groups(self.user['id']):
            if group['group_id'] in ('public', 'project'):
                continue
            ids = self.social_db.list_group_member_ids(group['group_id'])
            groups.append({**group, 'member_count': len(ids), 'avatar_member_ids': ids[:9]})
        return groups

    @staticmethod
    def _message(cid, uid, name, content, kind="text"):
        return dict(message_id=uuid.uuid4().hex, conversation_id=cid, sender_id=uid,
                    sender_name=name, content=content, kind=kind, timestamp=stamp())

    def anonymous_name(self, conversation_id, user_id):
        period = datetime.now().astimezone().date().isoformat()
        key = (conversation_id, user_id, period)
        if key not in self.anonymous_assignments:
            index = sum(ord(ch) for ch in f"{conversation_id}:{user_id}:{period}") % len(self.ANONYMOUS_NAMES)
            self.anonymous_assignments[key] = self.ANONYMOUS_NAMES[index]
        return self.anonymous_assignments[key]

    def send(self, item):
        if self.stop.is_set():
            raise ConnectionError("演示连接已关闭")
        self.outgoing.put_nowait(item)

    def close(self):
        self.stop.set()
