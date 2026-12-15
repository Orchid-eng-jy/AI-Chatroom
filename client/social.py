"""Friend directory and the notification workspace, driven by server state."""
import tkinter as tk
import time
from tkinter import simpledialog

from .search import alphabetical_key, initial, matches
from .wire import user_info, local_time
from .chat_widgets import RoundedEntry, FloatingMenu


class SocialMixin:
    def open_chat_actions(self):
        if self.chat_actions_menu and self.chat_actions_menu.window.winfo_exists():
            self.chat_actions_menu.close()
            return
        self.chat_actions_menu = FloatingMenu(self.sidebar_action_button, [
            (self.tr(text), command) for text, command in (
                ('发起群聊', self.open_create_group), ('发起私聊', self.find_private_contact), ('添加好友', self.request_friend))])

    def open_group_invite(self, cid=None):
        cid = cid or self.current
        if self.phase != 'online' or not cid or not cid.startswith('group:'):
            self.notice.set(self.tr('请先打开群聊并连接服务器'))
            return
        win = tk.Toplevel(self.root)
        win.title(self.tr('邀请成员'))
        win.transient(self.root)
        win.configure(bg='#F7F9FC')
        from .app import dpi_scale
        scale = dpi_scale(self.root)
        self.position_dialog(win, round(460 * scale), round(430 * scale))
        body = tk.Frame(win, bg='#F7F9FC', padx=22, pady=20)
        body.pack(fill='both', expand=True)
        self.label(body, self.tr('选择好友或填写数字账号'), 13, bold=True).pack(anchor='w', pady=(0, 12))
        account = tk.StringVar(win)
        RoundedEntry(body, textvariable=account, width=1).pack(fill='x', pady=8)
        friends = sorted(self.friends.values(), key=lambda p: alphabetical_key(p['name']))
        choices = tk.Listbox(body, exportselection=False, height=6)
        choices.pack(fill='both', expand=True, pady=8)
        for friend in friends:
            choices.insert('end', friend['name'] + ' · ' + friend.get('account_number', ''))
        def select(event=None):
            if choices.curselection():
                account.set(friends[choices.curselection()[0]].get('account_number', ''))
        choices.bind('<<ListboxSelect>>', select)
        status = tk.StringVar(win, self.tr('对方同意邀请后加入群聊'))
        self.label(body, textvariable=status, size=10, wraplength=round(390 * scale)).pack(anchor='w', pady=8)
        def submit():
            value = account.get().strip()
            if not value.isascii() or not value.isdecimal():
                status.set(self.tr('请输入对方的数字账号'))
                return
            if self.phase != 'online':
                status.set(self.tr('请先重新连接服务器。'))
                return
            try:
                rid = self.send_request('group_invite', group_id=cid[6:], account_number=value)
                self.pending[rid]['group_invite_ui'] = dict(window=win, status=status, button=button)
                button.configure(state='disabled')
            except ConnectionError as exc:
                status.set(str(exc))
        button = self.button(body, '发送邀请', submit, True)
        button.pack(anchor='e', pady=10)
        self.group_invite_controls = dict(window=win, account=account, submit=button, status=status)

    def group_invite_error(self, pending, message):
        ui = (pending or {}).get('group_invite_ui')
        if ui and ui['window'].winfo_exists():
            ui['status'].set(self.tr(message))
            ui['button'].configure(state='normal')

    def open_create_group(self):
        if self.phase != 'online':
            self.notice.set(self.tr('请先重新连接服务器。'))
            return
        existing = getattr(self, 'create_group_window', None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            return
        win = self.create_group_window = tk.Toplevel(self.root)
        win.title(self.tr('发起群聊'))
        win.transient(self.root)
        win.configure(bg='#F7F9FC')
        from .app import dpi_scale
        scale = dpi_scale(self.root)
        self.position_dialog(win, round(460 * scale), round(250 * scale))
        win.resizable(False, False)
        body = tk.Frame(win, bg='#F7F9FC', padx=22, pady=20)
        body.pack(fill='both', expand=True)
        self.label(body, self.tr('发起群聊'), 16, bold=True).pack(anchor='w', pady=(0, 15))
        self.label(body, self.tr('群名称（2～40 个字符）'), 10).pack(anchor='w')
        name = tk.StringVar(win)
        entry = RoundedEntry(body, textvariable=name, width=1)
        entry.pack(fill='x', pady=8)
        status = tk.StringVar(win)
        self.label(body, textvariable=status, size=9, fg='#74829A', wraplength=round(400 * scale)).pack(anchor='w', pady=4)
        actions = tk.Frame(body, bg=body.cget('bg'))
        actions.pack(fill='x', pady=(10, 0))
        self.button(actions, '取消', win.destroy).pack(side='right', padx=(8, 0))
        def submit():
            text = name.get().strip()
            if not 2 <= len(text) <= 40:
                status.set(self.tr('群名称长度应为 2～40 个字符'))
                return
            if any(item['kind'] == 'group_create' for item in self.pending.values()):
                return
            if self.phase != 'online':
                status.set(self.tr('请先重新连接服务器。'))
                return
            try:
                rid = self.send_request('group_create', name=text)
            except ConnectionError as error:
                status.set(str(error))
                return
            self.pending[rid]['group_create_ui'] = dict(window=win, status=status, button=button)
            button.configure(state='disabled')
            status.set(self.tr('正在创建群聊…'))
        button = self.button(actions, '创建群聊', submit, True)
        button.pack(side='right')
        entry.bind('<Return>', lambda event: submit())
        entry.focus_set()
        self.create_group_controls = dict(window=win, name=name, entry=entry, status=status, submit=button)

    def group_create_error(self, pending, message):
        ui = (pending or {}).get('group_create_ui')
        if ui and ui['window'].winfo_exists():
            ui['status'].set(self.tr(message))
            ui['button'].configure(state='normal')

    def initialize_social(self):
        self.friends = {}
        self.friend_pages = []
        self.notifications = []
        self.notification_next_offset = None
        self.notification_unread = 0
        self.notification_selected = None
        self.social_refresh_needed = False
        self.social_revision = 0
        self.social_synced_at = 0
        self.chat_actions_menu = None

    def restore_conversation(self, cid):
        hidden = self.account_settings.get('hidden', [])
        if cid in hidden:
            self.update_preferences(hidden=[item for item in hidden if item != cid])

    def sync_social(self):
        if self.phase != 'online' or self.transport is None:
            return
        if any(item['kind'] in ('friends', 'notifications') for item in self.pending.values()):
            self.social_refresh_needed = True
            return
        self.social_refresh_needed = False
        self.social_synced_at = time.monotonic()
        self.send_request('friends', offset=0)
        self.send_request('notifications', offset=0)

    def load_more_notifications(self):
        if self.phase == 'online' and self.notification_next_offset is not None:
            if not any(item['kind'] == 'notifications' for item in self.pending.values()):
                self.send_request('notifications', offset=self.notification_next_offset)

    def request_friend(self, user_id=None):
        if self.phase != 'online':
            self.notice.set(self.tr('请先重新连接服务器。'))
            return
        details = {}
        if user_id:
            if user_id in self.friends:
                self.notice.set(self.tr('你们已经是好友'))
                return
            details['user_id'] = user_id
        else:
            name = simpledialog.askstring(self.tr('添加好友'), self.tr('请输入对方的数字账号'), parent=self.root)
            if not name or not name.strip():
                return
            if not name.strip().isascii() or not name.strip().isdecimal():
                self.notice.set(self.tr('请输入对方的数字账号'))
                return
            details['account_number'] = name.strip()
        note = simpledialog.askstring(self.tr('好友申请'), self.tr('申请说明（最多 200 字，可留空）'), parent=self.root)
        if note is None:
            return
        if len(note) > 200:
            self.notice.set(self.tr('申请说明最多 200 字'))
            return
        try:
            self.send_request('friend_request', **details, message=note.strip())
        except ConnectionError as exc:
            self.notice.set(str(exc))

    def respond_friend(self, request_id, accept):
        if self.phase != 'online':
            self.notice.set(self.tr('请先重新连接服务器。'))
            return
        if any(item['kind'] == 'friend_respond' for item in self.pending.values()):
            return
        try:
            self.send_request('friend_respond', friend_request_id=request_id, accept=accept)
            self.draw_notification_detail()
        except ConnectionError as exc:
            self.notice.set(str(exc))

    def present_friends(self, query):
        self.search_choices = {}
        self.conversation_list.empty_text = self.tr('没有匹配的结果' if query.strip() else '暂无联系人，请先添加好友')
        rows = []
        online = self.online_directory_users()
        for uid, friend in self.friends.items():
            profile = {**friend, **self.profile_cache.get(uid, {})}
            if not matches(query, profile['name'], profile.get('account_number', ''), profile.get('username', '')):
                continue
            name = profile['name'] + ('' if uid in online else self.tr('（离线）'))
            rows.append(dict(id='dm:' + uid, text=name, preview=profile.get('account_number', ''),
                             avatar=self.avatar_factory.photo(profile, 44), count=0,
                             section=initial(profile['name']), match_query=query))
        rows.sort(key=lambda row: alphabetical_key(row['text']))
        self.conversation_list.replace(rows, self.directory_selected)

    def notification_text(self, item):
        data = item['data']
        if item['kind'] in ('friend_request', 'group_invitation'):
            peer = data['peer']
            name = peer.get('display_name') or peer['username']
            title = self.tr('向 {name} 发起好友申请' if data['direction'] == 'outgoing' else '{name} 请求添加你为好友', name=name)
            if item['kind'] == 'group_invitation':
                title = self.tr('邀请 {name} 加入 {group}' if data['direction'] == 'outgoing' else '{name} 邀请你加入 {group}', name=name, group=data['group_name'])
            status = self.tr({'pending': '等待对方处理' if data['direction'] == 'outgoing' else '等待你处理',
                              'accepted': '已通过', 'rejected': '已拒绝'}[data['status']])
            return title, status
        status = self.tr('你已加入群聊') if data['action'] == 'welcome' else self.tr(
            '{name} 创建了群聊' if data['action'] == 'created' else '{name} 加入了群聊', name=data['actor_name'])
        return self.tr('群通知 · {name}', name=data['group_name']), status

    def update_notification_badge(self):
        button = getattr(self, 'navigation_buttons', {}).get('notifications')
        if button:
            count = min(self.notification_unread, 99)
            button.configure(text=self.tr('通知') + (f' {count}{"+" if self.notification_unread > 99 else ""}' if count else ''))

    def present_notifications(self, query):
        self.search_choices = {}
        self.conversation_list.empty_text = self.tr('没有匹配的结果' if query.strip() else '暂无通知')
        self.sidebar_list_label.configure(text=self.tr('好友申请与群通知'))
        rows = []
        for item in self.notifications:
            title, status = self.notification_text(item)
            if not matches(query, title, status, item['data'].get('message', '')):
                continue
            peer = item['data'].get('peer')
            avatar = self.avatar_factory.photo(user_info(peer), 44) if peer else self.app_icon_images['small']
            rows.append(dict(id=item['notification_id'], text=title, preview=status,
                             avatar=avatar, count=0 if item.get('read_at') else 1,
                             section=self.tr('群邀请' if item['kind'] == 'group_invitation' else '好友申请' if peer else '群通知'), match_query=query))
        self.conversation_list.replace(rows, self.notification_selected)
        self.update_notification_badge()

    def select_notification(self, identifier):
        self.notification_selected = identifier
        item = next((row for row in self.notifications if row['notification_id'] == identifier), None)
        if item and not item.get('read_at') and self.phase == 'online':
            try:
                rid = self.send_request('notification_read', notification_id=identifier)
                self.pending[rid]['notification_id'] = identifier
            except ConnectionError as exc:
                self.notice.set(str(exc))
        self.draw_notification_detail()
        self.refresh_conversations()

    def draw_notification_detail(self):
        for child in self.directory_panel.winfo_children():
            child.destroy()
        card = tk.Frame(self.directory_panel, bg='#F8F9FC', padx=36, pady=30)
        card.pack(fill='both', expand=True)
        actions = tk.Frame(card, bg=card.cget('bg'))
        actions.pack(fill='x', pady=(0, 30))
        self.label(actions, self.tr('通知'), 18, bold=True).pack(side='left')
        refresh = self.button(actions, '刷新通知', self.sync_social)
        refresh.configure(state='normal' if self.phase == 'online' else 'disabled')
        refresh.pack(side='right')
        if self.notification_next_offset is not None:
            self.button(actions, '加载更多', self.load_more_notifications).pack(side='right', padx=8)
        item = next((row for row in self.notifications if row['notification_id'] == self.notification_selected), None)
        if not item:
            self.label(card, self.tr('选择通知查看详情'), 12, fg='#8190A3').pack(expand=True)
            return
        title, status = self.notification_text(item)
        self.label(card, title, 16, bold=True, wraplength=550, justify='left').pack(anchor='w')
        self.label(card, local_time(item['created_at'])[:19].replace('T', ' '), 10, fg='#8190A3').pack(anchor='w', pady=12)
        self.label(card, status, 12, fg='#4665E9', wraplength=550, justify='left').pack(anchor='w', pady=12)
        data = item['data']
        if item['kind'] in ('friend_request', 'group_invitation'):
            peer = data['peer']
            self.label(card, self.tr('账号：{account}', account=peer.get('account_number') or peer['username']), 11).pack(anchor='w', pady=8)
            if data.get('message'):
                self.label(card, data['message'], 12, wraplength=550, justify='left').pack(anchor='w', pady=18)
            if data['direction'] == 'incoming' and data['status'] == 'pending':
                buttons = tk.Frame(card, bg=card.cget('bg'))
                buttons.pack(anchor='w', pady=24)
                busy = self.phase != 'online' or any(p['kind'] in ('friend_respond', 'group_invite_respond') for p in self.pending.values())
                for text, accept in (('同意', True), ('拒绝', False)):
                    respond = (lambda value: self.respond_group_invite(data['invitation_id'], value)) if item['kind'] == 'group_invitation' else (lambda value: self.respond_friend(data['request_id'], value))
                    button = self.button(buttons, text, lambda value=accept, callback=respond: callback(value), accept)
                    button.configure(state='disabled' if busy else 'normal')
                    button.pack(side='left', padx=(0, 12))
            elif data['status'] == 'accepted':
                cid = 'group:' + data['group_id'] if item['kind'] == 'group_invitation' else 'dm:' + peer['user_id']
                if item['kind'] != 'group_invitation' or cid in {c['id'] for c in self.conversations}:
                    self.button(card, '进入群聊' if item['kind'] == 'group_invitation' else '发消息', lambda: self.open_directory_chat(cid), True).pack(anchor='w', pady=20)
        elif 'group:' + data['group_id'] in {c['id'] for c in self.conversations}:
            self.button(card, '进入群聊', lambda: self.open_directory_chat('group:' + data['group_id']), True).pack(anchor='w', pady=20)

    def receive_social(self, kind, data, rid, pending):
        if kind == 'notification.push':
            self.social_revision += 1
            existing = {item['notification_id']: item for item in self.notifications}
            existing.update({item['notification_id']: item for item in data['notifications']})
            self.notifications = sorted(existing.values(), key=lambda n: n['seq'], reverse=True)
            self.notification_unread = data['unread_count']
            self.update_notification_badge()
            self.refresh_conversations()
            if self.workspace == 'notifications':
                self.draw_notification_detail()
            return True
        if kind == 'social.changed':
            self.sync_social()
            self.send_request('groups')
            return True
        if kind == 'system.success' and data.get('action') in ('group.create', 'group.join'):
            self.pending.pop(rid, None)
            if data['action'] == 'group.create' and pending and pending['kind'] == 'group_create':
                group = data['group']
                cid = 'group:' + group['group_id']
                self.add_conversation(cid, group['name'], 'group')
                self.group_avatar_members[cid] = [self.user['id']]
                self.group_details[cid] = {**group, 'member_count': 1}
                ui = pending.get('group_create_ui')
                if ui and ui['window'].winfo_exists():
                    ui['window'].destroy()
                self.switch_conversation(cid)
                self.notice.set(self.tr('群聊已创建'))
            self.sync_social()
            self.send_request('groups')
            return True
        if kind == 'friend.list' and pending and pending['kind'] == 'friends':
            self.pending.pop(rid, None)
            if not pending.get('offset'):
                self.friend_pages = []
            self.friend_pages.extend(data['friends'])
            if data.get('next_offset') is not None:
                self.send_request('friends', offset=data['next_offset'])
                return True
            self.friends = {row['user_id']: user_info(row) for row in self.friend_pages}
            for uid, profile in self.friends.items():
                cached = self.profile_cache.get(uid, {})
                if profile.get('avatar_type') == 'upload' and cached.get('avatar_type') == 'upload':
                    profile['avatar_data'] = cached.get('avatar_data', '')
                self.profile_cache[uid] = {**cached, **profile}
                self.add_conversation('dm:' + uid, profile['name'], 'private')
                if profile.get('avatar_type') == 'upload' and not profile.get('avatar_data') and uid not in self.profile_queue:
                    self.profile_queue.append(uid)
        elif kind == 'notification.list' and pending and pending['kind'] == 'notifications':
            self.pending.pop(rid, None)
            if pending.get('social_revision', self.social_revision) != self.social_revision:
                self.sync_social()
                return True
            if not pending.get('offset'):
                self.notifications = []
            existing = {item['notification_id']: item for item in self.notifications}
            existing.update({item['notification_id']: item for item in data['notifications']})
            self.notifications = list(existing.values())
            self.notification_next_offset = data.get('next_offset')
            self.notification_unread = data.get('unread_count', 0)
        elif kind == 'system.success' and data.get('action') in ('group.invite', 'group.invite.respond'):
            self.pending.pop(rid, None)
            ui = (pending or {}).get('group_invite_ui')
            if ui and ui['window'].winfo_exists():
                ui['window'].destroy()
            self.notice.set(self.tr('群邀请已发送' if data['action'] == 'group.invite' else '群邀请已处理'))
            self.sync_social()
            if data['action'] == 'group.invite.respond' and data['status'] == 'accepted':
                group = data['group']
                cid = 'group:' + group['group_id']
                self.add_conversation(cid, group['name'], 'group')
                self.switch_conversation(cid)
                self.send_request('groups')
        elif kind == 'system.success' and data.get('action') in ('friend.request', 'friend.respond', 'notification.read'):
            self.pending.pop(rid, None)
            if data['action'] == 'notification.read':
                self.notification_unread = data['unread_count']
                identifier = pending.get('notification_id') if pending else None
                for item in self.notifications:
                    if item['notification_id'] == identifier:
                        item['read_at'] = True
            else:
                self.notice.set(self.tr('好友申请已发送' if data['action'] == 'friend.request' else '好友申请已处理'))
                self.sync_social()
        else:
            return False
        self.update_notification_badge()
        self.refresh_conversations()
        if self.workspace == 'notifications':
            self.draw_notification_detail()
        elif self.workspace == 'contacts':
            self.draw_directory_detail(self.directory_selected)
        if self.social_refresh_needed:
            self.sync_social()
        return True

    def respond_group_invite(self, invitation_id, accept):
        if self.phase != 'online':
            self.notice.set(self.tr('请先重新连接服务器。'))
            return
        if any(p['kind'] == 'group_invite_respond' for p in self.pending.values()):
            return
        try:
            self.send_request('group_invite_respond', invitation_id=invitation_id, accept=accept)
            self.draw_notification_detail()
        except ConnectionError as exc:
            self.notice.set(str(exc))
