"""Persistent friendships and account-scoped notifications.

Existing private conversations are deliberately not migrated into friendships.
All request decisions and the two friendship rows share one transaction.
"""
import json
import uuid
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


class SocialRepository:
    @staticmethod
    def initialize_social(conn):
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS friend_requests (
                request_id TEXT PRIMARY KEY,
                sender_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                recipient_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                message TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK(sender_id <> recipient_id)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_friend_pending_pair
                ON friend_requests(MIN(sender_id,recipient_id),MAX(sender_id,recipient_id))
                WHERE status='pending';
            CREATE TABLE IF NOT EXISTS friendships (
                owner_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                peer_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                PRIMARY KEY(owner_id,peer_id), CHECK(owner_id <> peer_id)
            );
            CREATE TABLE IF NOT EXISTS notifications (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                notification_id TEXT NOT NULL UNIQUE,
                user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                source_id TEXT NOT NULL,
                body TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                read_at TEXT,
                UNIQUE(user_id,kind,source_id)
            );
            CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id,seq);
            CREATE TABLE IF NOT EXISTS group_invitations (
                invitation_id TEXT PRIMARY KEY,
                group_id TEXT NOT NULL REFERENCES groups(group_id) ON DELETE CASCADE,
                inviter_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                recipient_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                status TEXT NOT NULL CHECK(status IN ('pending','accepted','rejected')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_group_invitation_pending
                ON group_invitations(group_id,recipient_id) WHERE status='pending';
        ''')

    @staticmethod
    def _notification(conn, user_id, kind, source_id, body=None):
        conn.execute('''INSERT OR IGNORE INTO notifications
            (notification_id,user_id,kind,source_id,body,created_at) VALUES (?,?,?,?,?,?)''',
            ('n_' + uuid.uuid4().hex, user_id, kind, source_id,
             json.dumps(body or {}, ensure_ascii=False), now()))

    def are_friends(self, user_id, peer_id):
        with self.connection() as conn:
            return conn.execute('SELECT 1 FROM friendships WHERE owner_id=? AND peer_id=?',
                                (user_id, peer_id)).fetchone() is not None

    def list_friends(self, user_id, offset=0, limit=200):
        with self.connection() as conn:
            rows = conn.execute('''SELECT u.user_id,u.username,u.account_number,u.display_name,
                u.bio,u.avatar_type,u.avatar_key FROM friendships f JOIN users u ON u.user_id=f.peer_id
                WHERE f.owner_id=? ORDER BY f.created_at,f.peer_id LIMIT ? OFFSET ?''',
                (user_id, limit, offset)).fetchall()
            return [dict(row) for row in rows]

    def create_friend_request(self, sender_id, recipient_id, message=''):
        if sender_id == recipient_id or recipient_id == 'u_agent':
            raise ValueError('不能向自己或 Agent 申请好友')
        with self.connection() as conn:
            if not conn.execute('SELECT 1 FROM users WHERE user_id=?', (recipient_id,)).fetchone():
                raise ValueError('用户不存在')
            if self.are_friends(sender_id, recipient_id):
                raise ValueError('你们已经是好友')
            existing = conn.execute('''SELECT * FROM friend_requests WHERE status='pending'
                AND ((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?))''',
                (sender_id, recipient_id, recipient_id, sender_id)).fetchone()
            if existing:
                if existing['sender_id'] == sender_id:
                    return dict(existing)  # Retries do not duplicate requests or notifications.
                raise ValueError('对方已发来好友申请，请到通知中处理')
            record = dict(request_id='f_' + uuid.uuid4().hex, sender_id=sender_id,
                          recipient_id=recipient_id, message=message, status='pending',
                          created_at=now(), updated_at=now())
            conn.execute('''INSERT INTO friend_requests
                (request_id,sender_id,recipient_id,message,status,created_at,updated_at)
                VALUES (:request_id,:sender_id,:recipient_id,:message,:status,:created_at,:updated_at)''', record)
            for uid in (sender_id, recipient_id):
                self._notification(conn, uid, 'friend_request', record['request_id'])
            return record

    def respond_friend_request(self, user_id, request_id, accept):
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM friend_requests WHERE request_id=?', (request_id,)).fetchone()
            if not row or row['recipient_id'] != user_id:
                raise PermissionError('只有申请接收人可以处理好友申请')
            status = 'accepted' if accept else 'rejected'
            if row['status'] != 'pending':
                if row['status'] == status:
                    return dict(row)
                raise ValueError('此申请已经处理')
            timestamp = now()
            conn.execute('UPDATE friend_requests SET status=?,updated_at=? WHERE request_id=?',
                         (status, timestamp, request_id))
            if accept:
                for owner, peer in ((user_id, row['sender_id']), (row['sender_id'], user_id)):
                    conn.execute('INSERT OR IGNORE INTO friendships VALUES (?,?,?)', (owner, peer, timestamp))
            conn.execute('''UPDATE notifications SET read_at=NULL WHERE kind='friend_request'
                            AND source_id=?''', (request_id,))
            return {**dict(row), 'status': status, 'updated_at': timestamp}

    def list_notifications(self, user_id, offset=0, limit=100, *, kind=None, source_id=None):
        with self.connection() as conn:
            sql, params = 'SELECT * FROM notifications WHERE user_id=?', [user_id]
            if kind is not None:
                sql += ' AND kind=? AND source_id=?'
                params.extend((kind, source_id))
            rows = conn.execute(sql + ' ORDER BY seq DESC LIMIT ? OFFSET ?', (*params, limit, offset)).fetchall()
            results = []
            for row in rows:
                item = dict(row)
                item['data'] = json.loads(item.pop('body'))
                if row['kind'] == 'friend_request':
                    request = conn.execute('SELECT * FROM friend_requests WHERE request_id=?',
                                           (row['source_id'],)).fetchone()
                    if not request:
                        continue
                    peer_id = request['recipient_id'] if request['sender_id'] == user_id else request['sender_id']
                    peer = conn.execute('''SELECT user_id,username,account_number,display_name,avatar_type,
                                           avatar_key FROM users WHERE user_id=?''', (peer_id,)).fetchone()
                    item['data'] = {**dict(request), 'peer': dict(peer),
                                    'direction': 'outgoing' if request['sender_id'] == user_id else 'incoming'}
                elif row['kind'] == 'group_invitation':
                    invitation = conn.execute('''SELECT i.*,g.name AS group_name FROM group_invitations i
                        JOIN groups g ON g.group_id=i.group_id WHERE invitation_id=?''', (row['source_id'],)).fetchone()
                    if not invitation:
                        continue
                    peer_id = invitation['recipient_id'] if invitation['inviter_id'] == user_id else invitation['inviter_id']
                    peer = conn.execute('SELECT user_id,username,account_number,display_name FROM users WHERE user_id=?', (peer_id,)).fetchone()
                    item['data'] = {**dict(invitation), 'peer': dict(peer),
                        'direction': 'outgoing' if invitation['inviter_id'] == user_id else 'incoming'}
                results.append(item)
            return results

    def create_group_invitation(self, inviter_id, group_id, recipient_id):
        with self.connection() as conn:
            if not conn.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?', (group_id, inviter_id)).fetchone():
                raise PermissionError('只有群成员可以邀请他人')
            if recipient_id in (inviter_id, 'u_agent') or not conn.execute('SELECT 1 FROM users WHERE user_id=?', (recipient_id,)).fetchone():
                raise ValueError('邀请对象无效')
            if conn.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?', (group_id, recipient_id)).fetchone():
                raise ValueError('对方已经是群成员')
            existing = conn.execute("SELECT * FROM group_invitations WHERE group_id=? AND recipient_id=? AND status='pending'", (group_id, recipient_id)).fetchone()
            if existing:
                if existing['inviter_id'] != inviter_id:
                    raise ValueError('该用户已有待处理的入群邀请')
                return dict(existing)
            record = dict(invitation_id='i_' + uuid.uuid4().hex, group_id=group_id, inviter_id=inviter_id,
                          recipient_id=recipient_id, status='pending', created_at=now(), updated_at=now())
            conn.execute('''INSERT INTO group_invitations VALUES
                (:invitation_id,:group_id,:inviter_id,:recipient_id,:status,:created_at,:updated_at)''', record)
            for uid in (inviter_id, recipient_id):
                self._notification(conn, uid, 'group_invitation', record['invitation_id'])
            return record

    def respond_group_invitation(self, user_id, invitation_id, accept):
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM group_invitations WHERE invitation_id=?', (invitation_id,)).fetchone()
            if not row or row['recipient_id'] != user_id:
                raise PermissionError('只有受邀用户可以处理群邀请')
            status = 'accepted' if accept else 'rejected'
            if row['status'] != 'pending':
                if row['status'] == status:
                    return {**dict(row), 'already_processed': True}
                raise ValueError('此邀请已经处理')
            if accept:
                if not conn.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?', (row['group_id'], row['inviter_id'])).fetchone():
                    raise ValueError('邀请人已离开群聊')
                conn.execute("INSERT OR IGNORE INTO group_members VALUES (?,?,'member',?)", (row['group_id'], user_id, now()))
            conn.execute('UPDATE group_invitations SET status=?,updated_at=? WHERE invitation_id=?', (status, now(), invitation_id))
            conn.execute("UPDATE notifications SET read_at=NULL WHERE kind='group_invitation' AND source_id=?", (invitation_id,))
            return {**dict(row), 'status': status}

    def unread_notification_count(self, user_id):
        with self.connection() as conn:
            return conn.execute('SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL',
                                (user_id,)).fetchone()[0]

    def read_notification(self, user_id, notification_id):
        with self.connection() as conn:
            conn.execute('UPDATE notifications SET read_at=? WHERE user_id=? AND notification_id=?',
                         (now(), user_id, notification_id))

    def notify_group(self, group_id, action, actor_id, recipients):
        group = self.get_group(group_id)
        actor = self.get_user_by_id(actor_id)
        body = dict(group_id=group_id, group_name=group['name'], action=action,
                    actor_id=actor_id, actor_name=actor.get('display_name') or actor['username'])
        source_id = uuid.uuid4().hex
        with self.connection() as conn:
            for uid in recipients:
                self._notification(conn, uid, 'group', source_id, body)
