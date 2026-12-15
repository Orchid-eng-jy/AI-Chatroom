"""Conversation isolation and idempotent message reconciliation, independent of GUI."""
from collections import defaultdict


class ChatStore:
    def __init__(self):
        self.messages = defaultdict(list)

    def add(self, message):
        if not isinstance(message, dict):
            raise ValueError("消息必须是对象")
        for field in ("conversation_id", "message_id", "content"):
            if not isinstance(message.get(field), str):
                raise ValueError(f"消息缺少有效的 {field}")
        items = self.messages[message["conversation_id"]]
        request_id = message.get("client_request_id")
        for existing in items:
            if existing["message_id"] == message["message_id"] or (
                    request_id and existing.get("client_request_id") == request_id):
                existing.update(message)
                return False
        items.append(dict(message))
        items.sort(key=lambda m: m.get("timestamp", ""))
        if len(items) > 500:
            del items[:-500]
        return True

    def status(self, rid, status, message_id=None):
        for items in self.messages.values():
            for msg in items:
                if msg.get("client_request_id") == rid:
                    msg["status"] = status
                    if message_id:
                        msg["message_id"] = message_id

    def search(self, cid, keyword):
        return [m for m in self.messages[cid] if keyword.casefold() in m["content"].casefold()]
