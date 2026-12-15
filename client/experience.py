"""Settings, account-scoped presentation, directories and debounced search."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import Image

from .chat_widgets import RoundedButton, RoundedEntry, RoundedFrame, CircleCheck, Tooltip
from .glass import GlassLogin
from .i18n import LANGUAGES, Translator
from .preferences import Preferences
from .search import alphabetical_key, initial, keywords, match_spans, matches, normalized
from .version import __version__


class ExperienceMixin:
    def initialize_experience(self):
        self.initialize_social()
        self.demo_social_db = None
        self.preferences = Preferences()
        self.account_settings = self.preferences.account()
        self.translator = Translator(self.preferences.data.get('language', 'zh_CN'))
        self.workspace = 'messages'
        self.directory_selected = None
        self.group_details = {}
        self.group_member_cache = {}
        self.group_member_pages = {}
        self.group_agent_online = {}
        self.members_requested_at = {}
        self.member_signature = None
        self.search_job = None
        self.global_search_request = None
        self.global_search_query = ''
        self.server_search_hits = []
        self.search_choices = {}
        self.extra_history_db = None
        self.highlight_query = ''
        self.profile_queue = []

    def tr(self, text, **values):
        return self.translator.text(text, **values)

    def server_key(self):
        return 'demo' if self.is_demo else f'{self.host.get().strip().lower()}:{int(self.port.get())}'

    def bind_account_preferences(self):
        self.account_settings = self.preferences.bind(self.server_key(), self.user['id'])
        self.translator = Translator(self.account_settings.get('language', 'zh_CN'))

    def update_preferences(self, **changes):
        if self.preferences.owner is None:
            self.bind_account_preferences()
        self.account_settings = self.preferences.update(**changes)

    def show_glass_login(self):
        self.clear()
        self.screen = 'login'
        from .app import dpi_scale
        backdrop = GlassLogin(self.root, self, dpi_scale(self.root))
        backdrop.pack(fill='both', expand=True)
        form = backdrop.form
        self.label(form, self.tr('创建新账号' if self.registering else '欢迎回来'), 22, bold=True).pack(anchor='w', pady=(0, 8))
        self.label(form, self.tr('创建成功后自动进入公共聊天室。' if self.registering else '首次使用请选择下方的「注册账号」。'), 9,
                   fg='#73839A', wraplength=390, justify='left').pack(anchor='w', pady=(0, 18))
        self.label(form, self.tr('运行方式'), 9, fg='#73839A').pack(anchor='w')
        mode_shell = RoundedFrame(form, fill='#F0F2F5', padding=4)
        mode_shell.pack(fill='x', pady=(5, 12))
        self.style.configure('Glass.TCombobox', padding=6, borderwidth=0, fieldbackground='#F0F2F5', background='#F0F2F5')
        self.style.map('Glass.TCombobox', fieldbackground=[('readonly', '#F0F2F5')], selectbackground=[('readonly', '#F0F2F5')], selectforeground=[('readonly', '#263B59')])
        self.mode_box = ttk.Combobox(mode_shell.body, textvariable=self.mode, state='readonly', width=30, style='Glass.TCombobox',
                                     values=[self.tr('小组服务器'), self.tr('演示模式 · 无需服务器')])
        self.mode_box.pack(fill='x')
        self.mode_box.bind('<<ComboboxSelected>>', self.toggle_mode)
        settings = tk.Frame(form, bg=form.cget('bg'))
        settings.pack(fill='x')
        self.settings_open = tk.BooleanVar(self.root, False)
        self.settings_button = CircleCheck(settings, text=self.tr('连接设置'), variable=self.settings_open,
                                           command=self.toggle_mode, bg=form.cget('bg'))
        self.settings_button.pack(anchor='w')
        address = self.address_fields = tk.Frame(settings, bg=form.cget('bg'))
        self.host_entry = RoundedEntry(address, textvariable=self.host, width=23, placeholder=self.tr('服务器地址'))
        self.host_entry.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.port_entry = RoundedEntry(address, textvariable=self.port, width=6)
        self.port_entry.pack(side='right')
        self.label(form, self.tr('昵称' if self.registering else '数字账号'), 9, fg='#73839A').pack(anchor='w', pady=(12, 5))
        self.username_entry = RoundedEntry(form, textvariable=self.username, width=28)
        self.username_entry.pack(fill='x')
        if self.registering:
            self.label(form, self.tr('账号由系统自动分配'), 9, fg='#73839A', wraplength=380, justify='left').pack(anchor='w', pady=(8, 4))
        self.label(form, self.tr('密码 · 6–128 个字符' if self.registering else '密码 · 演示模式可留空'), 9, fg='#73839A').pack(anchor='w', pady=(14, 5))
        self.password_entry = RoundedEntry(form, textvariable=self.password, show='●', width=28)
        self.password_entry.pack(fill='x')
        self.password_entry.bind('<Return>', lambda event: self.login_button.invoke())
        self.login_button = self.button(form, '注册并进入聊天室' if self.registering else '进入聊天室',
                                       lambda: self.authenticate('register' if self.registering else 'login'), True)
        self.login_button.pack(fill='x', pady=(20, 8))
        self.register_button = self.button(form, '返回登录' if self.registering else '注册账号', self.toggle_registration)
        self.register_button.pack(fill='x')
        self.login_notice = self.label(form, textvariable=self.notice, size=9, fg='#99684D', wraplength=390, justify='left')
        self.login_notice.pack(fill='x', pady=(12, 0))
        self.toggle_mode()
        if self.registering:
            self.mode_box.configure(state='disabled')

    def open_settings(self, selected='account'):
        win = tk.Toplevel(self.root)
        win.title(self.tr('设置'))
        win.transient(self.root)
        win.configure(bg='#F7F9FC')
        from .app import dpi_scale
        scale = dpi_scale(self.root)
        self.position_dialog(win, round(760 * scale), round(650 * scale))
        win.minsize(round(650 * scale), round(540 * scale))
        nav = tk.Frame(win, bg='#E9EDF3', padx=12, pady=18)
        nav.pack(side='left', fill='y')
        panel = tk.Frame(win, bg='#F7F9FC', padx=26, pady=22)
        panel.pack(side='left', fill='both', expand=True)

        def section(key):
            for child in panel.winfo_children():
                child.destroy()
            title = {'account': '账户与存储', 'language': '语言', 'reply': 'AI 帮我回复', 'about': '关于AI-Chatroom'}[key]
            self.label(panel, self.tr(title), 17, bold=True).pack(anchor='w', pady=(0, 20))
            if key == 'account':
                avatar = self.avatar_factory.photo(self.user, 64)
                photo = tk.Label(panel, image=avatar, bg=panel.cget('bg'))
                photo.image = avatar
                photo.pack(anchor='w')
                self.label(panel, self.user['name'], 14, bold=True).pack(anchor='w', pady=(10, 4))
                self.label(panel, self.tr('账号：{account}', account=self.user.get('account_number') or self.user.get('username', '')), 10).pack(anchor='w')
                self.button(panel, '头像与个人资料', self.open_profile).pack(anchor='w', pady=(10, 16))
                keep_pending = tk.BooleanVar(win, self.account_settings.get('keep_pending', True))
                keep_history = tk.BooleanVar(win, self.account_settings.get('keep_history', True))
                for text, variable in (('保留本机离线待发消息', keep_pending), ('保留本机聊天记录', keep_history)):
                    CircleCheck(panel, self.tr(text), variable, bg=panel.cget('bg')).pack(anchor='w', pady=5)
                self.label(panel, self.tr('关闭保存会清除此账号的本机缓存；服务器记录不会删除。'), 9, fg='#77859A', wraplength=410, justify='left').pack(anchor='w', pady=8)
                self.label(panel, self.tr('当前会话中的消息仍可使用，退出后不再保留。'), 9, fg='#77859A', wraplength=410, justify='left').pack(anchor='w')

                def save_storage():
                    from .local_storage import change_storage
                    choices = dict(keep_pending=keep_pending.get(), keep_history=keep_history.get())
                    try:
                        if self.outbox:
                            self.outbox, self.history_cache, self.extra_history_db = change_storage(
                                self.outbox, self.history_cache, self.extra_history_db, demo=self.is_demo, **choices)
                        self.update_preferences(**choices)
                        self.notice.set(self.tr('设置已保存'))
                    except (OSError, sqlite3.Error) as error:
                        self.notice.set(str(error))
                self.button(panel, '保存设置', save_storage, True).pack(anchor='w', pady=(16, 10))
                self.button(panel, '退出登录', lambda: (win.destroy(), self.logout())).pack(anchor='w')
            elif key == 'reply':
                self.draw_auto_reply_settings(panel, win)
            elif key == 'language':
                self.label(panel, self.tr('界面语言'), 11).pack(anchor='w')
                value = tk.StringVar(win, LANGUAGES[self.translator.language])
                ttk.Combobox(panel, textvariable=value, values=list(LANGUAGES.values()), state='readonly').pack(anchor='w', fill='x', pady=(8, 18))
                self.label(panel, self.tr('仅系统界面和提示切换语言，昵称、简介及消息保持原样。'), 10, wraplength=410, justify='left').pack(anchor='w')
                def apply():
                    language = next(code for code, name in LANGUAGES.items() if name == value.get())
                    win.destroy()
                    self.change_language(language)
                    self.open_settings('language')
                self.button(panel, '应用语言', apply, True).pack(anchor='w', pady=20)
            else:
                self.label(panel, 'AI-Chatroom', 22, bold=True).pack(anchor='w')
                self.label(panel, self.tr('版本：{version}', version=__version__), 11).pack(anchor='w', pady=15)
                update = self.button(panel, '检查更新', lambda: None)
                update.configure(state='disabled')
                update.pack(anchor='w', pady=10)
                self.label(panel, self.tr('GitHub 更新源尚未配置'), 10, fg='#77859A', wraplength=410, justify='left').pack(anchor='w')
        for key, text in (('account', '账户与存储'), ('reply', 'AI 帮我回复'), ('language', '语言'), ('about', '关于AI-Chatroom')):
            self.button(nav, text, lambda value=key: section(value)).pack(fill='x', pady=5)
        section(selected)

    def change_language(self, language):
        demo = self.is_demo
        self.preferences.set_language(language)
        self.account_settings = self.preferences.account()
        self.translator = Translator(language)
        for field in ('notice', 'connection', 'agent_text', 'chat_subtitle', 'counter', 'style_label', 'search_info'):
            value = getattr(self, field, None)
            if hasattr(value, 'refresh'):
                value.refresh()
        self.mode.set(self.tr('演示模式 · 无需服务器' if demo else '小组服务器'))
        if self.screen == 'login':
            self.show_login()
            return
        cid, workspace = self.current, self.workspace
        draft = self.editor.get('1.0', 'end-1c')
        effects = self.selected_effects()
        if cid:
            self.drafts[cid] = draft
        self.private_alert.dismiss()
        self.current = None
        self.show_chat()
        if cid and cid in {conv['id'] for conv in self.conversations}:
            self.switch_conversation(cid)
            self.editor.delete('1.0', 'end')
            self.editor.insert('1.0', draft)
        for effect in effects:
            if effect in self.style_effect_vars:
                self.style_effect_vars[effect].set(True)
        self.update_style_label()
        self.show_workspace(workspace)

    def show_workspace(self, workspace):
        self.workspace = workspace
        if workspace == 'notifications' and self.phase == 'online':
            self.sync_social()
        if workspace == 'messages':
            self.directory_panel.grid_remove()
            self.chat_main.grid()
            self.info_rail.grid()
            self.read_visible_chat()
        else:
            self.chat_main.grid_remove()
            self.info_rail.grid_remove()
            self.directory_panel.grid(row=0, column=2, sticky='nsew')
            if workspace == 'notifications':
                self.draw_notification_detail()
            else:
                self.draw_directory_detail(self.directory_selected)
        self.sidebar_heading.configure(text=self.tr({'messages': '消息', 'contacts': '联系人', 'online_users': '在线用户列表', 'groups': '群聊', 'notifications': '通知'}[workspace]))
        self.sidebar_list_label.configure(text=self.tr('会话列表' if workspace == 'messages' else '按首字母排序'))
        for key, button in self.navigation_buttons.items():
            button.configure(bg='#C6DCF7' if workspace == key else '#DCE8F4')
        self.refresh_conversations()

    def draw_directory_detail(self, cid=None):
        for child in self.directory_panel.winfo_children():
            child.destroy()
        is_group = bool(cid and cid.startswith('group:'))
        online_person = self.online_directory_users().get(cid[3:]) if cid and self.workspace == 'online_users' else None
        if (not cid or (self.workspace in ('contacts', 'online_users') and is_group)
                or (self.workspace == 'groups' and not is_group)
                or (self.workspace == 'contacts' and cid[3:] not in self.friends)
                or (self.workspace == 'online_users' and not online_person)):
            self.label(self.directory_panel, self.tr('选择群聊查看资料' if self.workspace == 'groups' else '选择联系人查看资料'), 13, fg='#8190A3').pack(expand=True)
            return
        conv = {'id': cid, 'name': online_person['name']} if online_person else next((row for row in self.conversations if row['id'] == cid), None)
        if not conv:
            return
        card = tk.Frame(self.directory_panel, bg='#F8F9FC', padx=46, pady=40)
        card.pack(fill='both', expand=True)
        profile = self.profile_cache.get(cid[3:], {'name': conv['name']}) if not is_group else None
        if is_group:
            members = [self.profile_cache.get(uid, {'id': uid, 'name': '友'}) for uid in self.group_avatar_members.get(cid, [])]
            image = self.avatar_factory.group(members, 80)
        else:
            image = self.avatar_factory.photo(profile, 80)
        heading = tk.Frame(card, bg=card.cget('bg'))
        heading.pack(fill='x', pady=(0, 24))
        avatar = tk.Label(heading, image=image, bg=card.cget('bg'))
        avatar.image = image
        avatar.pack(side='left', padx=(0, 22))
        identity = tk.Frame(heading, bg=card.cget('bg'))
        identity.pack(side='left', fill='x', expand=True)
        self.label(identity, conv['name'], 18, bold=True, wraplength=500, justify='left').pack(anchor='w')
        account = cid[6:] if is_group else profile.get('account_number') or profile.get('username') or cid[3:]
        self.label(identity, self.tr('群账号：{account}' if is_group else '账号：{account}', account=account), 10, fg='#8491A2', wraplength=500, justify='left').pack(anchor='w', pady=(8, 0))
        tk.Frame(card, bg='#E6EAF0', height=1).pack(fill='x', pady=(0, 24))
        self.label(card, self.tr('群组资料' if is_group else '简介'), 11, fg='#8290A2').pack(anchor='w')
        if is_group:
            metadata = self.group_details.get(cid, {})
            count = metadata.get('member_count', len(self.group_avatar_members.get(cid, [])))
            self.label(card, self.tr('成员：{count}', count=count), 12).pack(anchor='w', pady=18)
            for uid in self.group_avatar_members.get(cid, []):
                member = self.profile_cache.get(uid)
                if member:
                    self.label(card, member['name'], 11).pack(anchor='w', pady=4)
        else:
            self.label(card, profile.get('bio') or self.tr('暂无简介'), 12, wraplength=550, justify='left').pack(anchor='w', pady=20)
        if cid == 'dm:' + self.user.get('id', ''):
            self.button(card, '个人资料', self.open_profile, True).pack(anchor='w', pady=28)
        else:
            self.button(card, '进入群聊' if is_group else '发消息', lambda: self.open_directory_chat(cid), True).pack(anchor='w', pady=28)
            if is_group:
                self.button(card, '邀请成员', lambda: self.open_group_invite(cid)).pack(anchor='w')
            if not is_group and cid[3:] not in self.friends:
                self.button(card, '添加好友', lambda: self.request_friend(cid[3:])).pack(anchor='w')

    def open_directory_chat(self, cid):
        if self.workspace == 'online_users':
            person = self.online_directory_users().get(cid[3:])
            if not person:
                return
            self.add_conversation(cid, person['name'], 'private')
        elif cid.startswith('dm:') and cid[3:] in self.friends:
            self.add_conversation(cid, self.friends[cid[3:]]['name'], 'private')
        self.restore_conversation(cid)
        self.sidebar_query.set('')
        self.show_workspace('messages')
        self.switch_conversation(cid)

    def sidebar_item_selected(self, identifier):
        if self.workspace == 'notifications':
            self.select_notification(identifier)
            return
        if identifier in self.search_choices:
            result = self.search_choices[identifier]
            cid = result['cid']
            if result['kind'] == 'message':
                query = self.sidebar_query.get()
                self.open_directory_chat(cid)
                self.highlight_query = query
                self.search_results = [result['message']]
                self.search_info.set(self.tr('聊天记录'))
                self.render_messages(True)
            elif self.workspace != 'messages':
                self.directory_selected = cid
                self.show_workspace('groups' if cid.startswith('group:') else 'contacts')
                self.fetch_directory_profile(cid)
            else:
                self.open_directory_chat(cid)
            return
        if self.workspace == 'messages':
            self.switch_conversation(identifier)
        else:
            self.directory_selected = identifier
            self.draw_directory_detail(identifier)
            self.fetch_directory_profile(identifier)
            self.refresh_conversations()

    def fetch_directory_profile(self, cid):
        if cid.startswith('dm:') and self.phase == 'online':
            rid = self.send_request('profile_get', user_id=cid[3:])
            self.pending[rid]['directory_profile'] = cid

    def drain_profile_queue(self):
        if self.phase != 'online' or self.is_demo:
            return
        active = sum(bool(value.get('avatar_only')) for value in self.pending.values())
        while self.profile_queue and active < 2:
            uid = self.profile_queue.pop(0)
            if uid in self.avatar_requests:
                continue
            self.avatar_requests.add(uid)
            rid = self.send_request('profile_get', user_id=uid)
            self.pending[rid]['avatar_only'] = True
            active += 1

    def online_directory_users(self):
        if self.phase != 'online':
            return {}
        return {user['id']: user for user in self.users if user.get('online') and user['id'] != 'u_agent'}

    def present_online_users(self, query):
        people = self.online_directory_users()
        self.sidebar_list_label.configure(text=self.tr('在线人数：{count}', count=len(people)))
        self.conversation_list.empty_text = self.tr(
            '连接已断开' if self.phase != 'online' else '没有匹配的结果' if query.strip() else '暂无在线用户')
        self.search_choices = {}
        visible = []
        for uid, user in people.items():
            profile = {**self.profile_cache.get(uid, {}), **user}
            if not matches(query, user['name'], profile.get('account_number', ''), profile.get('username', '')):
                continue
            visible.append(dict(id='dm:' + uid, text=user['name'],
                preview=profile.get('account_number') or profile.get('username') or self.tr('在线'),
                avatar=self.avatar_factory.photo(profile, 44), count=0,
                section=initial(user['name']), match_query=query))
        visible.sort(key=lambda row: alphabetical_key(row['text']))
        if self.directory_selected and self.directory_selected not in {'dm:' + uid for uid in people}:
            self.directory_selected = None
            self.draw_directory_detail()
        self.conversation_list.replace(visible, self.directory_selected)

    def present_sidebar(self, rows, query):
        self.all_sidebar_rows = rows
        if self.workspace == 'notifications':
            self.present_notifications(query)
            return
        if self.workspace == 'contacts':
            self.present_friends(query)
            return
        if self.workspace == 'online_users':
            self.present_online_users(query)
            return
        self.conversation_list.empty_text = self.tr('没有匹配的结果')
        if query.strip():
            if self.global_search_query != query:
                self.schedule_global_search()
            else:
                self.render_global_results()
            return
        self.search_choices = {}
        pins = self.account_settings.get('pinned', [])
        hidden = self.account_settings.get('hidden', [])
        if self.workspace == 'messages':
            visible = [dict(row, pinned=row['id'] in pins) for row in rows if row['id'] not in hidden]
            order = {row['id']: index for index, row in enumerate(rows)}
            visible.sort(key=lambda row: (0, pins.index(row['id'])) if row['id'] in pins else (1, order[row['id']]))
            selected = self.current
        else:
            groups = self.workspace == 'groups'
            visible = [dict(row, preview=row['text'] if groups else self.profile_cache.get(row['id'][3:], {}).get('account_number', ''), pinned=False)
                       for row in rows if row['id'].startswith('group:') == groups and row['id'] != 'dm:u_agent']
            visible.sort(key=lambda row: alphabetical_key(row['text']))
            for row in visible:
                row['section'] = initial(row['text'])
            selected = self.directory_selected
        self.conversation_list.replace(visible, selected)

    def conversation_context_menu(self, event):
        if self.workspace != 'messages':
            return
        cid = self.conversation_list.identifier_at(event.y)
        if not cid:
            return
        cid = self.search_choices.get(cid, {}).get('cid', cid)
        menu = tk.Menu(self.root, tearoff=False)
        pinned = cid in self.account_settings.get('pinned', [])
        menu.add_command(label=self.tr('取消置顶' if pinned else '置顶聊天'), command=lambda: self.pin_conversation(cid, not pinned))
        menu.add_command(label=self.tr('不显示该聊天'), command=lambda: self.hide_conversation(cid))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def pin_conversation(self, cid, enabled=True):
        pins = list(self.account_settings.get('pinned', []))
        if enabled and cid not in pins:
            pins.append(cid)
        elif not enabled and cid in pins:
            pins.remove(cid)
        self.update_preferences(pinned=pins)
        self.refresh_conversations()

    def hide_conversation(self, cid):
        hidden = list(self.account_settings.get('hidden', []))
        if cid not in hidden:
            hidden.append(cid)
        self.update_preferences(hidden=hidden)
        self.refresh_conversations()
        self.notice.set(self.tr('聊天已隐藏，可通过搜索找到；聊天记录未删除。'))

    def schedule_global_search(self, *args):
        if self.search_job is not None:
            self.root.after_cancel(self.search_job)
        query = self.sidebar_query.get().strip()
        self.global_search_request = None
        if not query:
            self.global_search_query = ''
            self.server_search_hits = []
            self.search_job = None
            self.refresh_conversations()
            return
        self.search_job = self.root.after(220, self.start_global_search)

    def start_global_search(self):
        self.search_job = None
        if self.screen != 'chat':
            return
        query = self.sidebar_query.get().strip()
        self.global_search_query = query
        self.server_search_hits = []
        self.refresh_conversations()
        if query and self.workspace not in ('online_users', 'contacts', 'notifications') and self.phase == 'online' and not self.is_demo:
            rid = self.send_request('search_all', keyword=query, limit=80)
            self.pending[rid]['keyword'] = query
            self.global_search_request = rid

    def local_search_messages(self, query):
        results = {}
        sources = list(self.store.messages.items())
        if self.is_demo:
            sources += list(self.demo_history.items())
        for cid, messages in sources:
            for message in messages:
                if matches(query, message['content']):
                    results[(cid, message['message_id'])] = dict(message)
        if self.history_cache:
            db = self.history_cache.db
            db.create_function('CASEFOLD', 1, normalized, deterministic=True)
            sql = 'SELECT cid,body,status FROM history_messages WHERE server=? AND user_id=?'
            parameters = list(self.history_cache.owner)
            for token in keywords(query)[:8]:
                sql += " AND CASEFOLD(content) LIKE ? ESCAPE '\\'"
                parameters.append('%' + token.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%')
            sql += ' ORDER BY timestamp DESC LIMIT 80'
            for cid, body, status in db.execute(sql, parameters):
                message = json.loads(body)
                if status:
                    message['status'] = status
                results[(cid, message['message_id'])] = message
        for message in self.server_search_hits:
            results[(message['conversation_id'], message['message_id'])] = message
        return sorted(results.values(), key=lambda row: row.get('timestamp', ''), reverse=True)[:80]

    def render_global_results(self):
        if self.workspace == 'notifications':
            self.present_notifications(self.sidebar_query.get())
            return
        if self.workspace == 'contacts':
            self.present_friends(self.sidebar_query.get())
            return
        if self.workspace == 'online_users':
            self.present_online_users(self.sidebar_query.get())
            return
        query = self.global_search_query
        if not query or self.sidebar_query.get().strip() != query:
            return
        rows, choices = [], {}
        base = {row['id']: row for row in self.all_sidebar_rows}
        for group, title in ((False, '联系人'), (True, '群聊')):
            candidates = []
            for conv in self.conversations:
                cid = conv['id']
                if cid.startswith('group:') != group or cid == 'dm:u_agent':
                    continue
                profile = self.profile_cache.get(cid[3:], {})
                if matches(query, conv['name'], profile.get('account_number', ''), profile.get('username', '')):
                    candidates.append(conv)
            for conv in sorted(candidates, key=lambda row: alphabetical_key(row['name']))[:40]:
                cid = conv['id']
                if cid in base:
                    profile = self.profile_cache.get(cid[3:], {})
                    preview = base[cid]['preview'] if group else profile.get('account_number') or profile.get('username') or base[cid]['preview']
                    section = title if group or cid[3:] in self.friends else '聊天对象'
                    rows.append({**base[cid], 'preview': preview, 'section': self.tr(section), 'match_query': query})
                    choices[cid] = {'kind': 'group' if group else 'contact', 'cid': cid}
        for message in self.local_search_messages(query):
            cid = message['conversation_id']
            conv = next((row for row in self.conversations if row['id'] == cid), None)
            name = conv['name'] if conv else message.get('conversation_name', cid)
            if conv is None:
                self.add_conversation(cid, name, 'group' if cid.startswith('group:') else 'private')
            identifier = 'message:' + cid + ':' + message['message_id']
            avatar = base[cid]['avatar'] if cid in base else self.app_icon_images['small']
            rows.append(dict(id=identifier, text=name, preview=message['content'], avatar=avatar, count=0,
                             section=self.tr('聊天记录'), match_query=query))
            choices[identifier] = {'kind': 'message', 'cid': cid, 'message': message}
        self.search_choices = choices
        self.conversation_list.replace(rows, None)

    def choose_background(self, reset=False):
        if not self.current:
            return
        if self.preferences.owner is None:
            self.bind_account_preferences()
        backgrounds = dict(self.account_settings.get('backgrounds', {}))
        if reset:
            backgrounds.pop(self.current, None)
        else:
            path = filedialog.askopenfilename(parent=self.root, title=self.tr('更换聊天背景'),
                filetypes=[(self.tr('图片'), '*.png *.jpg *.jpeg *.webp'), (self.tr('所有文件'), '*.*')])
            if not path:
                return
            try:
                with Image.open(path) as source:
                    image = source.convert('RGB')
                    image.thumbnail((1920, 1440), Image.Resampling.LANCZOS)
                    filename = hashlib.sha256(self.current.encode()).hexdigest()[:24] + '.png'
                    destination = self.preferences.media_folder() / filename
                    image.save(destination, 'PNG', optimize=True)
                backgrounds[self.current] = str(destination)
            except (OSError, ValueError, Image.DecompressionBombError):
                self.notice.set(self.tr('操作未完成，请重试。'))
                return
        self.update_preferences(backgrounds=backgrounds)
        self.apply_chat_background()
        self.notice.set(self.tr('背景已更新'))

    def apply_chat_background(self):
        if hasattr(self, 'transcript') and self.transcript.winfo_exists():
            path = self.account_settings.get('backgrounds', {}).get(self.current)
            self.transcript.set_wallpaper(path)

    def highlight_message(self, widget, text):
        if self.highlight_query:
            widget.tag_configure('search_match', background='#FFF0B5', foreground='#85551B', font=('Microsoft YaHei UI', 10, 'bold'))
            for start, end in match_spans(text, self.highlight_query):
                widget.tag_add('search_match', f'1.0+{start}c', f'1.0+{end}c')
