"""Reply drafts and opt-in delayed acknowledgements scoped to this signed-in client."""
import re
import sqlite3
import uuid
import tkinter as tk
from tkinter import ttk

from .chat_widgets import CircleCheck, RoundedEntry, FloatingMenu
from .transport import stamp

REPLY_STYLES = {'serious': '严肃', 'playful': '俏皮', 'teasing': '调侃', 'sarcastic': '讽刺',
                'humorous': '幽默', 'literary': '文艺', 'custom': '自定义'}


class ReplyMixin:
    def initialize_replies(self):
        self.auto_reply_jobs = {}
        self.info_menu = None

    def position_dialog(self, win, width, height):
        self.root.update_idletasks()
        width = min(width, self.root.winfo_screenwidth() - 24)
        height = min(height, self.root.winfo_screenheight() - 60)
        x = max(12, min(self.root.winfo_screenwidth() - width - 12,
                       self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2))
        y = max(30, min(self.root.winfo_screenheight() - height - 30,
                       self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2))
        win.geometry(f'{width}x{height}+{x}+{y}')

    def open_assistant(self):
        self.ensure_agent_conversation()
        self.show_workspace('messages')
        self.switch_conversation('dm:u_agent')

    def toggle_info_menu(self):
        if self.info_menu and self.info_menu.window.winfo_exists():
            self.info_menu.close()
            return
        items = [
            (self.tr('同步记录'), self.sync_records),
            (self.tr('更换聊天背景'), self.choose_background),
            (self.tr('使用默认聊天背景'), lambda: self.choose_background(reset=True))]
        if self.current and self.current.startswith('group:'):
            items.insert(0, (self.tr('邀请成员'), self.open_group_invite))
        self.info_menu = FloatingMenu(self.info_menu_button, items)

    def cancel_auto_reply(self, cid=None):
        for key in ([cid] if cid else list(self.auto_reply_jobs)):
            job = self.auto_reply_jobs.pop(key, None)
            if job:
                self.root.after_cancel(job['timer'])

    def schedule_auto_reply(self, message):
        settings = self.account_settings.get('auto_reply', {})
        cid, uid = message.get('conversation_id', ''), message.get('sender_id')
        if (not settings.get('enabled') or self.phase != 'online' or not cid.startswith('dm:')
                or cid == 'dm:u_agent' or uid in (None, self.user.get('id'), 'u_agent', 'agent')
                or cid[3:] != uid or message.get('kind') not in ('text', None)):
            return
        profile = self.profile_cache.get(uid, {})
        names = {message.get('sender_name'), profile.get('name'), profile.get('display_name')}
        if uid not in settings.get('contacts', []) and not names.intersection(settings.get('names', ['老板', '组长'])):
            return
        self.cancel_auto_reply(cid)
        owner = self.user.get('id')
        timer = self.root.after(60000, lambda: self.fire_auto_reply(cid, owner))
        self.auto_reply_jobs[cid] = dict(timer=timer, owner=owner, message_id=message.get('message_id'))

    def fire_auto_reply(self, cid, owner):
        job = self.auto_reply_jobs.pop(cid, None)
        settings = self.account_settings.get('auto_reply', {})
        if (not job or owner != self.user.get('id') or self.phase != 'online' or not settings.get('enabled')):
            return
        if any(row.get('message_id') == job['message_id'] and row.get('is_recalled') for row in self.store.messages[cid]):
            return
        try:
            self.open_outbox()
            name = next((row['name'] for row in self.conversations if row['id'] == cid), cid)
            content = settings.get('content', '好的，收到！').strip()
            if not 1 <= len(content) <= 5000:
                return
            item = self.outbox.add(uuid.uuid4().hex, cid, name, content, stamp(), anonymous=False)
            self.show_waiting(item)
            self.restore_conversation(cid)
            self.flush_outbox()
            self.refresh_conversations()
            if self.current == cid:
                self.render_messages()
            self.notice.set(self.tr('自动回复已提交'))
        except (OSError, ValueError, ConnectionError, sqlite3.Error) as error:
            self.notice.set(str(error))

    def draw_auto_reply_settings(self, panel, win):
        settings = self.account_settings.get('auto_reply', {})
        enabled = tk.BooleanVar(win, settings.get('enabled', False))
        CircleCheck(panel, self.tr('启用 60 秒自动回复'), enabled, bg=panel.cget('bg')).pack(anchor='w', pady=8)
        self.label(panel, self.tr('仅处理指定联系人的私聊；连续来信合并计时，手动回复会取消。'), 9,
                   fg='#74829A', wraplength=420, justify='left').pack(anchor='w', pady=(0, 12))
        self.label(panel, self.tr('客户端需保持在线运行；断线或退出会取消计时。'), 9,
                   fg='#74829A', wraplength=420, justify='left').pack(anchor='w', pady=(0, 8))
        self.label(panel, self.tr('匹配昵称（用逗号分隔）'), 10).pack(anchor='w')
        names = tk.StringVar(win, ', '.join(settings.get('names', ['老板', '组长'])))
        RoundedEntry(panel, textvariable=names).pack(fill='x', pady=(5, 12))
        self.label(panel, self.tr('额外指定联系人'), 10).pack(anchor='w')
        choices = sorted((row for row in self.conversations if row['id'].startswith('dm:') and row['id'] != 'dm:u_agent'), key=lambda row: row['name'])
        contact_box = tk.Listbox(panel, selectmode='multiple', exportselection=False, height=5,
            bg='white', bd=0, highlightthickness=1, highlightbackground='#D8E0ED', selectbackground='#DDE8FF', selectforeground='#1C2941')
        contact_box.pack(fill='x', pady=(5, 12))
        for index, contact in enumerate(choices):
            profile = self.profile_cache.get(contact['id'][3:], {})
            contact_box.insert('end', contact['name'] + '  ' + profile.get('account_number', ''))
            if contact['id'][3:] in settings.get('contacts', []):
                contact_box.selection_set(index)
        self.label(panel, self.tr('自动回复内容'), 10).pack(anchor='w')
        content = tk.Text(panel, height=3, wrap='word', bd=0, padx=10, pady=8, highlightthickness=1, highlightbackground='#D8E0ED')
        content.insert('1.0', settings.get('content', '好的，收到！'))
        content.pack(fill='x', pady=6)
        status = tk.StringVar(win)
        self.label(panel, textvariable=status, size=9, fg='#74829A', wraplength=420).pack(anchor='w', pady=6)
        def save():
            text = content.get('1.0', 'end-1c').strip()
            if not 1 <= len(text) <= 5000:
                status.set(self.tr('回复内容需为 1～5000 字'))
                return
            rule_names = list(dict.fromkeys(name.strip() for name in re.split('[,，;；\n]', names.get()) if name.strip()))
            selected = [choices[index]['id'][3:] for index in contact_box.curselection()]
            selected += [uid for uid in settings.get('contacts', []) if 'dm:' + uid not in {row['id'] for row in choices}]
            try:
                self.update_preferences(auto_reply=dict(enabled=enabled.get(), names=rule_names, contacts=selected, content=text))
            except OSError as error:
                status.set(str(error))
                return
            self.cancel_auto_reply()
            status.set(self.tr('设置已保存'))
        self.button(panel, '保存设置', save, True).pack(anchor='w', pady=8)
        self.auto_reply_controls = dict(enabled=enabled, names=names, contacts=contact_box, content=content, save=save)

    def open_reply_helper(self):
        if not self.current:
            return
        cid = self.current
        win = tk.Toplevel(self.root)
        win.title(self.tr('帮我回复'))
        win.transient(self.root)
        win.configure(bg='#F7F9FC')
        from .app import dpi_scale
        scale = dpi_scale(self.root)
        self.position_dialog(win, round(620 * scale), round(570 * scale))
        win.minsize(round(500 * scale), round(480 * scale))
        body = tk.Frame(win, bg='#F7F9FC', padx=20, pady=18)
        body.pack(fill='both', expand=True)
        self.label(body, self.tr('帮我回复'), 17, bold=True).pack(anchor='w')
        self.label(body, self.chat_title.get(), 10, fg='#74829A').pack(anchor='w', pady=(6, 10))
        self.label(body, self.tr('回复风格'), 10).pack(anchor='w')
        style = tk.StringVar(win, self.tr('严肃'))
        ttk.Combobox(body, textvariable=style, values=[self.tr(value) for value in REPLY_STYLES.values()], state='readonly').pack(fill='x', pady=6)
        self.label(body, self.tr('自定义提示词（可选，最多 1000 字）'), 10).pack(anchor='w', pady=(8, 0))
        prompt = tk.Text(body, height=3, wrap='word', bd=0, padx=8, pady=6)
        prompt.pack(fill='x', pady=6)
        status = tk.StringVar(win, self.tr('读取当前会话最近 40 条记录；生成结果仅作为草稿，不会自动发送。'))
        self.label(body, textvariable=status, size=9, fg='#74829A', wraplength=round(550 * scale), justify='left').pack(anchor='w', pady=7)
        result = tk.Text(body, height=5, wrap='word', bd=0, padx=10, pady=8)
        result.pack(fill='both', expand=True, pady=6)
        actions = tk.Frame(body, bg=body.cget('bg'))
        actions.pack(fill='x', pady=8)
        apply = self.button(actions, '填入草稿', lambda: self.apply_reply_draft(cid, result.get('1.0', 'end-1c'), win), True)
        apply.configure(state='disabled')
        apply.pack(side='right')
        def generate():
            if self.phase != 'online':
                status.set(self.tr('请连接服务器后生成回复'))
                return
            instruction = prompt.get('1.0', 'end-1c').strip()
            key = next(key for key, value in REPLY_STYLES.items() if self.tr(value) == style.get())
            if len(instruction) > 1000 or (key == 'custom' and not instruction):
                status.set(self.tr('请填写有效的自定义提示词（最多 1000 字）'))
                return
            try:
                rid = self.send_request('reply_suggest', conversation_id=cid, style=key, prompt=instruction)
            except (ValueError, ConnectionError) as error:
                status.set(str(error))
                return
            win.reply_rid = rid
            self.pending[rid]['reply_ui'] = dict(window=win, status=status, result=result, generate=generate_button, apply=apply)
            generate_button.configure(state='disabled')
            status.set(self.tr('正在生成回复…'))
        generate_button = self.button(actions, '生成回复', generate)
        generate_button.pack(side='left')
        self.button(actions, '自动回复设置', lambda: self.open_settings('reply')).pack(side='left', padx=8)
        self.reply_controls = dict(window=win, style=style, prompt=prompt, result=result, status=status, generate=generate_button, apply=apply, cid=cid)

    def apply_reply_draft(self, cid, text, win):
        if not text.strip():
            return
        if cid == self.current:
            old = self.editor.get('1.0', 'end-1c')
            self.editor.insert('end', ('\n' if old.strip() else '') + text.strip())
            self.update_count()
        else:
            old = self.drafts.get(cid, '')
            self.drafts[cid] = old + ('\n' if old.strip() else '') + text.strip()
        win.destroy()
        self.notice.set(self.tr('回复已加入原会话草稿，点击发送后才会发出。'))

    def receive_reply_suggestion(self, rid, data):
        pending = self.pending.pop(rid, None)
        if not pending or pending['kind'] != 'reply_suggest':
            return
        ui = pending.get('reply_ui')
        if not ui or not ui['window'].winfo_exists() or getattr(ui['window'], 'reply_rid', None) != rid:
            return
        ui['generate'].configure(state='normal')
        ui['result'].delete('1.0', 'end')
        ui['result'].insert('1.0', data.get('content', ''))
        ui['apply'].configure(state='normal' if data.get('content', '').strip() else 'disabled')
        ui['status'].set(self.tr('本地示例（未调用 LLM），可编辑后填入草稿。') if data.get('fallback') else self.tr('回复已生成，可编辑后填入草稿。'))

    def reply_error(self, pending, message):
        ui = (pending or {}).get('reply_ui')
        if ui and ui['window'].winfo_exists():
            ui['status'].set(self.tr(message))
            ui['generate'].configure(state='normal')
