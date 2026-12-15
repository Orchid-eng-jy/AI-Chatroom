"""Authenticated social actions; all returned lists are scoped to the session."""
class SocialService:
    def __init__(self, db, manager, response):
        self.db, self.manager, self.response = db, manager, response

    async def changed(self, recipients):
        for uid in set(recipients):
            await self.manager.send_to_user(uid, self.response({'request_id': ''}, 'social.changed', {}))

    async def push(self, recipient, kind, source_id):
        data = dict(notifications=self.db.list_notifications(recipient, kind=kind, source_id=source_id),
                    unread_count=self.db.unread_notification_count(recipient))
        await self.manager.send_to_user(recipient, self.response({'request_id': ''}, 'notification.push', data))

    def peer_id(self, payload):
        peer_id = payload.get('user_id')
        if peer_id is not None:
            if not isinstance(peer_id, str) or not peer_id:
                raise ValueError('用户 ID 无效')
            return peer_id
        account = payload.get('account_number', payload.get('username'))
        if not isinstance(account, str) or not account.strip().isascii() or not account.strip().isdecimal():
            raise ValueError('请输入对方的数字账号')
        peer = self.db.get_user_by_account_number(account.strip())
        if not peer:
            raise ValueError('用户不存在')
        return peer['user_id']

    async def handle(self, session, message):
        kind, payload, uid = message['type'], message['payload'], session.user_id
        if kind in ('friend.list', 'notification.list'):
            offset = payload.get('offset', 0)
            if type(offset) is not int or offset < 0:
                raise ValueError('列表起始位置无效')
            limit = 200 if kind == 'friend.list' else 100
            rows = (self.db.list_friends if kind == 'friend.list' else self.db.list_notifications)(uid, offset, limit + 1)
            data = {('friends' if kind == 'friend.list' else 'notifications'): rows[:limit],
                    'next_offset': offset + limit if len(rows) > limit else None}
            if kind == 'notification.list':
                data['unread_count'] = self.db.unread_notification_count(uid)
            return self.response(message, kind, data)
        if kind == 'friend.request':
            peer_id = self.peer_id(payload)
            note = payload.get('message', '')
            if not isinstance(note, str) or len(note) > 200:
                raise ValueError('申请说明最多 200 字')
            result = self.db.create_friend_request(uid, peer_id, note.strip())
            await self.push(peer_id, 'friend_request', result['request_id'])
        elif kind == 'friend.respond':
            request_id, accept = payload.get('friend_request_id'), payload.get('accept')
            if not isinstance(request_id, str) or not request_id or type(accept) is not bool:
                raise ValueError('好友申请参数无效')
            result = self.db.respond_friend_request(uid, request_id, accept)
            await self.push(result['sender_id'], 'friend_request', request_id)
            await self.changed([result['sender_id']])
        elif kind == 'group.invite':
            group_id = payload.get('group_id')
            if not isinstance(group_id, str) or not group_id:
                raise ValueError('群账号无效')
            result = self.db.create_group_invitation(uid, group_id, self.peer_id(payload))
            await self.push(result['recipient_id'], 'group_invitation', result['invitation_id'])
        elif kind == 'group.invite.respond':
            invitation_id, accept = payload.get('invitation_id'), payload.get('accept')
            if not isinstance(invitation_id, str) or type(accept) is not bool:
                raise ValueError('群邀请参数无效')
            result = self.db.respond_group_invitation(uid, invitation_id, accept)
            result['group'] = self.db.get_group(result['group_id'])
            await self.push(result['inviter_id'], 'group_invitation', invitation_id)
            if accept and not result.get('already_processed'):
                recipients = self.db.list_group_member_ids(result['group_id'])
                self.db.notify_group(result['group_id'], 'joined', uid, recipients)
                await self.changed(peer for peer in recipients if peer != uid)
        elif kind == 'notification.read':
            notification_id = payload.get('notification_id')
            if not isinstance(notification_id, str) or not notification_id:
                raise ValueError('通知 ID 无效')
            self.db.read_notification(uid, notification_id)
            result = {'unread_count': self.db.unread_notification_count(uid)}
        else:
            raise ValueError('不支持的通知或好友操作')
        return self.response(message, 'system.success', {'action': kind, **result})
