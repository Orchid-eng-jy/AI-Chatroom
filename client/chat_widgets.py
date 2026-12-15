import tkinter as tk
import math
import time
from tkinter import font as tkfont
from .search import match_spans


def rounded(canvas, x1, y1, x2, y2, radius=10, **options):
    radius = min(radius, max(0, (x2 - x1) / 2), max(0, (y2 - y1) / 2))
    return canvas.create_polygon(
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
        smooth=True, splinesteps=24, **options)


def ellipsize(value, font, width):
    value = str(value).replace('\n', ' ')
    if font.measure(value) <= width:
        return value
    while value and font.measure(value + '...') > width:
        value = value[:-1]
    return value + '...'


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text, self.timer, self.window = widget, text, None, None
        widget.bind('<Enter>', self.schedule, add='+')
        widget.bind('<Leave>', self.hide, add='+')
        widget.bind('<ButtonPress>', self.hide, add='+')
        widget.bind('<Destroy>', self.hide, add='+')

    def schedule(self, event=None):
        self.hide()
        self.timer = self.widget.after(450, self.show)

    def show(self):
        self.timer = None
        if not self.widget.winfo_exists():
            return
        self.window = tk.Toplevel(self.widget)
        self.window.overrideredirect(True)
        self.window.attributes('-topmost', True)
        self.window.geometry(f'+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 5}')
        tk.Label(self.window, text=self.text, bg='#394452', fg='white', padx=9, pady=5).pack()

    def hide(self, event=None):
        if self.timer:
            self.widget.after_cancel(self.timer)
            self.timer = None
        if self.window:
            self.window.destroy()
            self.window = None


class RoundedButton(tk.Canvas):
    """Keyboard-accessible rounded action, retaining Button's command/state API."""
    def __init__(self, parent, text='', command=None, bg='#EEF1F8', fg='#1C2941',
                 activebackground='#E3E8F3', activeforeground=None, font=None,
                 padx=12, pady=7, image=None, **kw):
        self.options = dict(text=text, command=command, bg=bg, fg=fg, state=kw.pop('state', 'normal'),
                            activebackground=activebackground, activeforeground=activeforeground or fg,
                            disabledforeground=kw.pop('disabledforeground', '#A2A9B3'), font=font or ('Microsoft YaHei UI', 9))
        self.hover = False
        self.padx, self.pady, self.image = padx, pady, image
        for key in ('relief', 'bd', 'highlightbackground', 'highlightcolor', 'cursor', 'highlightthickness', 'takefocus'):
            kw.pop(key, None)
        super().__init__(parent, bg=parent.cget('bg'), highlightthickness=0, bd=0,
                         takefocus=True, cursor='hand2', **kw)
        self.bind('<Configure>', self.draw)
        self.bind('<Enter>', lambda e: self.set_hover(True))
        self.bind('<Leave>', lambda e: self.set_hover(False))
        self.bind('<Button-1>', lambda e: (self.focus_set(), self.invoke()))
        self.bind('<Return>', lambda e: self.invoke())
        self.bind('<space>', lambda e: self.invoke())
        self.bind('<FocusIn>', self.draw)
        self.bind('<FocusOut>', self.draw)
        self.resize()

    def resize(self):
        font = tkfont.Font(self, font=self.options['font'])
        image_height = self.image.height() + 4 if self.image else 0
        width = max(font.measure(self.options['text']), self.image.width() if self.image else 0) + 2 * self.padx
        super().configure(width=width, height=font.metrics('linespace') + 2 * self.pady + image_height)
        self.draw()

    def set_hover(self, value):
        self.hover = value
        self.draw()

    def draw(self, event=None):
        self.delete('all')
        width, height = self.winfo_width(), self.winfo_height()
        if width <= 1:
            width, height = int(super().cget('width')), int(super().cget('height'))
        disabled = str(self.options['state']) == 'disabled'
        fill = '#E1E5EB' if disabled else self.options['activebackground' if self.hover else 'bg']
        foreground = self.options['disabledforeground'] if disabled else self.options['activeforeground' if self.hover else 'fg']
        rounded(self, 1, 1, width - 1, height - 1, 10, fill=fill,
                outline='#9AB5D8' if self.focus_get() == self else fill)
        y = height / 2
        if self.image:
            self.create_image(width / 2, self.pady + self.image.height() / 2, image=self.image)
            y = height - self.pady - tkfont.Font(self, font=self.options['font']).metrics('linespace') / 2
        self.create_text(width / 2, y, text=self.options['text'], fill=foreground, font=self.options['font'])
        super().configure(cursor='arrow' if disabled else 'hand2')

    def configure(self, cnf=None, **kw):
        options = dict(cnf or {}, **kw)
        resize = 'text' in options or 'font' in options
        for key in list(options):
            if key in self.options:
                self.options[key] = options.pop(key)
        if options:
            super().configure(**options)
        self.resize() if resize else self.draw()

    config = configure

    def cget(self, key):
        return self.options[key] if key in self.options else super().cget(key)

    __getitem__ = cget

    def invoke(self):
        if self.options['state'] != 'disabled' and self.options['command']:
            return self.options['command']()


class RoundedFrame(tk.Canvas):
    def __init__(self, parent, fill='white', radius=12, padding=10, border='#E0E4EA', **kw):
        super().__init__(parent, bg=parent.cget('bg'), bd=0, highlightthickness=0, **kw)
        self.fill, self.radius, self.padding, self.border = fill, radius, padding, border
        self.body = tk.Frame(self, bg=fill)
        self.window_id = self.create_window(padding, padding, window=self.body, anchor='nw')
        self.bind('<Configure>', self.layout)
        self.body.bind('<Configure>', self.layout)

    def layout(self, event=None):
        width = self.winfo_width()
        if width <= 1:
            return
        self.itemconfigure(self.window_id, width=max(1, width - self.padding * 2))
        height = self.body.winfo_reqheight() + 2 * self.padding
        if int(self.cget('height')) != height:
            self.configure(height=height)
        tk.Canvas.delete(self, 'outline')
        rounded(self, 1, 1, width - 1, height - 1, self.radius,
                fill=self.fill, outline=self.border, tags='outline')
        self.tag_lower('outline')


class FloatingMenu:
    """A titleless, rounded action list anchored next to its trigger."""
    def __init__(self, anchor, actions):
        self.window = tk.Toplevel(anchor)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.transient(anchor.winfo_toplevel())
        self.window.configure(bg='#F3F5FA')
        frame = RoundedFrame(self.window, fill='white', border='#D8E0ED', padding=7)
        frame.pack(fill='both', expand=True)
        self.buttons = []
        for title, command in actions:
            def invoke(action=command):
                self.close()
                action()
            button = RoundedButton(frame.body, title, invoke, bg='white', activebackground='#EAF0FC', padx=15, pady=10)
            button.pack(fill='x', pady=1)
            self.buttons.append(button)
        self.window.geometry('220x160')
        self.window.update_idletasks()
        width = max(220, frame.body.winfo_reqwidth() + 14)
        height = sum(button.winfo_reqheight() + 2 for button in self.buttons) + 14
        x = min(anchor.winfo_rootx() + anchor.winfo_width() - width, anchor.winfo_screenwidth() - width - 8)
        y = min(anchor.winfo_rooty() + anchor.winfo_height() + 4, anchor.winfo_screenheight() - height - 8)
        self.window.geometry(f'{width}x{height}+{max(0, x)}+{max(0, y)}')
        self.window.bind('<Escape>', lambda event: self.close())
        self.window.bind('<Button-1>', self.outside)
        self.window.deiconify()
        self.window.grab_set()
        self.window.focus_set()

    def outside(self, event):
        win = self.window
        if not (win.winfo_rootx() <= event.x_root < win.winfo_rootx() + win.winfo_width()
                and win.winfo_rooty() <= event.y_root < win.winfo_rooty() + win.winfo_height()):
            self.close()

    def close(self):
        if self.window.winfo_exists():
            if self.window.grab_current() is self.window:
                self.window.grab_release()
            self.window.destroy()


class RoundedEntry(RoundedFrame):
    def __init__(self, parent, textvariable=None, placeholder='', search_icon=False, **kw):
        self.variable = textvariable if textvariable is not None else tk.StringVar(parent)
        self.placeholder_text = placeholder
        self._entry = None
        super().__init__(parent, fill='#F0F2F5', padding=8, border='#E0E4EA')
        if search_icon:
            icon = tk.Canvas(self.body, width=23, height=24, bg=self.fill, bd=0, highlightthickness=0)
            icon.pack(side='left', padx=(0, 6))
            icon.create_oval(3, 3, 15, 15, outline='#8D97A5', width=1.5)
            icon.create_line(14, 14, 20, 21, fill='#8D97A5', width=1.5)
        self._entry = tk.Entry(self.body, textvariable=self.variable, relief='flat', bd=0,
                               bg=self.fill, fg='#273345', insertbackground='#4665E9', **kw)
        self._entry.pack(side='left', fill='both', expand=True)
        self.placeholder = tk.Label(self._entry, text=placeholder, bg=self.fill, fg='#929AA6', anchor='w', cursor='xterm')
        self.placeholder.bind('<Button-1>', lambda e: self._entry.focus_set())
        trace_id = self.variable.trace_add('write', self.update_placeholder)
        self._entry.bind('<Destroy>', lambda e: self.variable.trace_remove('write', trace_id))
        self.update_placeholder()

    def update_placeholder(self, *args):
        if self.variable.get() or not self.placeholder_text:
            self.placeholder.place_forget()
        else:
            self.placeholder.place(x=0, y=0, relheight=1, relwidth=1)

    def bind(self, sequence=None, func=None, add=None):
        if self._entry is not None and sequence != '<Configure>':
            return self._entry.bind(sequence, func, add)
        return super().bind(sequence, func, add)

    def focus_set(self):
        self._entry.focus_set()

    def get(self):
        return self._entry.get()

    def delete(self, *args):
        return self._entry.delete(*args)

    def insert(self, *args):
        return self._entry.insert(*args)

    def select_range(self, *args):
        return self._entry.selection_range(*args)

    selection_range = select_range

    def selection_clear(self):
        return self._entry.selection_clear()

    def icursor(self, index):
        return self._entry.icursor(index)

    def configure(self, cnf=None, **kw):
        options = dict(cnf or {}, **kw)
        for key in ('state', 'show'):
            if key in options and self._entry is not None:
                self._entry.configure(**{key: options.pop(key)})
        if options:
            super().configure(**options)

    config = configure


class CircleCheck(tk.Canvas):
    def __init__(self, parent, text, variable, command=None, bg='white', fg='#74829A', **kw):
        self.variable, self.command, self.text, self.foreground, self.state = variable, command, text, fg, 'normal'
        font = tkfont.Font(parent, family='Microsoft YaHei UI', size=9)
        super().__init__(parent, width=font.measure(text) + 34, height=29,
                         bg=bg, bd=0, highlightthickness=0, cursor='hand2', takefocus=True)
        self.trace_id = variable.trace_add('write', self.draw)
        self.bind('<Button-1>', lambda e: self.invoke())
        self.bind('<space>', lambda e: self.invoke())
        self.bind('<Destroy>', lambda e: variable.trace_remove('write', self.trace_id))
        self.draw()

    def draw(self, *args):
        self.delete('all')
        checked = self.variable.get()
        self.create_oval(3, 7, 20, 24, fill='#4A5360' if checked else self.cget('bg'), outline='#697483', width=1.5)
        if checked:
            self.create_line(7, 15, 10, 18, 16, 12, fill='white', width=2.4,
                             capstyle='round', joinstyle='round')
        self.create_text(31, 15, text=self.text, anchor='w', fill=self.foreground, font=('Microsoft YaHei UI', 9))

    def configure(self, cnf=None, **kw):
        options = dict(cnf or {}, **kw)
        if 'state' in options:
            self.state = options.pop('state')
        if options:
            super().configure(**options)
        self.draw()

    config = configure

    def invoke(self):
        if self.state != 'disabled':
            self.variable.set(not self.variable.get())
            if self.command:
                self.command()


class WheelScroller:
    """Coalesce wheel/trackpad deltas into short pixel-based eased movements."""
    def __init__(self, canvas, on_move=None):
        self.canvas, self.job, self.target = canvas, None, None
        self.on_move = on_move
        self.last_tick = None
        canvas.configure(yscrollincrement=1)
        canvas.bind('<Destroy>', self.destroy, add='+')

    def bind_tree(self, widget):
        widget.bind('<MouseWheel>', self.wheel)
        for child in widget.winfo_children():
            self.bind_tree(child)

    def wheel(self, event):
        if not event.delta:
            return 'break'
        extent = self.canvas.cget('scrollregion')
        if not extent:
            return 'break'
        bounds = self.canvas.tk.splitlist(extent)
        total = float(bounds[3]) - float(bounds[1])
        limit = max(0, total - self.canvas.winfo_height())
        if not limit:
            return 'break'
        current = self.canvas.yview()[0] * total
        self.target = max(0, min(limit, (self.target if self.target is not None else current) - event.delta * .6))
        if self.job is None:
            self.last_tick = time.perf_counter()
            self.job = self.canvas.after(16, self.tick)
        return 'break'

    def tick(self):
        self.job = None
        bounds = self.canvas.tk.splitlist(self.canvas.cget('scrollregion'))
        if not bounds or self.target is None:
            return
        total = max(1, float(bounds[3]) - float(bounds[1]))
        self.target = min(self.target, max(0, total - self.canvas.winfo_height()))
        current = self.canvas.yview()[0] * total
        now = time.perf_counter()
        ratio = 1 - math.exp(-max(.001, now - self.last_tick) / .045)
        self.last_tick = now
        distance = self.target - current
        final = abs(distance) < 2.5
        position = self.target if final else current + distance * ratio
        self.canvas.yview_moveto(position / total)
        if self.on_move:
            self.on_move()
        if final:
            self.target = None
        else:
            self.job = self.canvas.after(16, self.tick)

    def cancel(self):
        if self.job is not None:
            self.canvas.after_cancel(self.job)
        self.job, self.target = None, None

    def destroy(self, event=None):
        if event is None or event.widget is self.canvas:
            self.cancel()


class SmoothScrollbar(tk.Canvas):
    """Auto-hiding capsule thumb without arrow buttons."""
    def __init__(self, parent, command, **kw):
        super().__init__(parent, width=9, bg=parent.cget('bg'), bd=0, highlightthickness=0, **kw)
        self.command, self.first, self.last, self.drag_y = command, 0., 1., None
        self.bind('<Configure>', self.draw)
        self.bind('<Button-1>', self.press)
        self.bind('<B1-Motion>', self.drag)
        self.bind('<ButtonRelease-1>', lambda e: setattr(self, 'drag_y', None))
        self.bind('<MouseWheel>', lambda e: self.command('scroll', -int(e.delta / 120), 'units'))

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        if self.first <= 0.0001 and self.last >= .9999:
            self.grid_remove()
        elif not self.winfo_manager():
            self.grid()
        self.draw()

    def draw(self, event=None):
        self.delete('all')
        height = self.winfo_height()
        if height <= 4 or self.last - self.first >= .9999:
            return
        self.thumb_top = max(2, min(height - 24, height * self.first))
        self.thumb_bottom = min(height - 2, max(height * self.last, self.thumb_top + 22))
        rounded(self, 2, self.thumb_top, 7, self.thumb_bottom,
                3, fill='#B6BEC9', outline='')

    def press(self, event):
        height = max(1, self.winfo_height())
        if getattr(self, 'thumb_top', self.first * height) <= event.y <= getattr(self, 'thumb_bottom', self.last * height):
            self.drag_y = event.y
            self.drag_first = self.first
        else:
            self.command('moveto', max(0, min(1, event.y / height - (self.last - self.first) / 2)))

    def drag(self, event):
        if self.drag_y is not None:
            self.command('moveto', max(0, min(1 - (self.last - self.first),
                self.drag_first + (event.y - self.drag_y) / max(1, self.winfo_height()))))


class ConversationList(tk.Canvas):
    """Conversation cards; IDs and selection remain separate from display filtering."""
    def __init__(self, parent, on_select, background):
        super().__init__(parent, bg=background, bd=0, highlightthickness=0, takefocus=True)
        self.on_select, self.rows, self.selected, self.query, self.hit_rows = on_select, {}, None, '', []
        self.title_font = tkfont.Font(self, family='Microsoft YaHei UI', size=10)
        self.preview_font = tkfont.Font(self, family='Microsoft YaHei UI', size=9)
        self.bold_title_font = tkfont.Font(self, family='Microsoft YaHei UI', size=10, weight='bold')
        self.bold_preview_font = tkfont.Font(self, family='Microsoft YaHei UI', size=9, weight='bold')
        self.empty_text = '没有匹配的聊天对象'
        self.wheel_scroller = WheelScroller(self)
        self.bind('<Configure>', self.draw)
        self.bind('<Button-1>', self.click)
        self.bind('<MouseWheel>', self.wheel_scroller.wheel)
        self.bind('<Up>', lambda e: self.move_selection(-1))
        self.bind('<Down>', lambda e: self.move_selection(1))

    def yview(self, *args):
        if args:
            self.wheel_scroller.cancel()
        return super().yview(*args)

    def replace(self, rows, selected, query=''):
        changed_query = self.query != query.casefold().strip()
        self.rows = {row['id']: row for row in rows}
        self.selected, self.query = selected, query.casefold().strip()
        self.draw()
        if changed_query:
            self.yview_moveto(0)

    def draw(self, event=None):
        self.delete('all')
        width = max(100, self.winfo_width())
        row_height = max(78, self.title_font.metrics('linespace') + self.preview_font.metrics('linespace') + 34)
        self.hit_rows = []
        y = 4
        section = None
        for cid, row in self.rows.items():
            if self.query and self.query not in (row['text'] + ' ' + row.get('search_text', row['preview'])).casefold():
                continue
            selected = cid == self.selected
            if row.get('section') and row['section'] != section:
                section = row['section']
                self.create_text(12, y + 14, text=section, font=self.bold_preview_font, fill='#77859A', anchor='w')
                y += 32
            if selected:
                rounded(self, 3, y, width - 3, y + row_height - 3, 12, fill='#4388F5', outline='')
            elif row.get('pinned'):
                rounded(self, 3, y, width - 3, y + row_height - 3, 12, fill='#D9E0EA', outline='')
            elif row.get('agent'):
                rounded(self, 3, y, width - 3, y + row_height - 3, 12, fill='#E3EAFE', outline='#C8D4F4')
            self.create_image(34, y + row_height / 2 - 1, image=row['avatar'])
            if row.get('agent'):
                rounded(self, 36, y + row_height / 2 + 8, 57, y + row_height / 2 + 23, 5, fill='#4665E9', outline='')
                self.create_text(46, y + row_height / 2 + 15, text='AI', fill='white', font=('Microsoft YaHei UI', 7, 'bold'))
            available = max(18, width - 87)
            if row['count']:
                available = max(18, available - 27)
            self.highlighted_text(65, y + row_height / 2 - 12, row['text'], available, self.bold_title_font if row.get('agent') else self.title_font,
                                  self.bold_title_font, 'white' if selected else '#1C2941', row.get('match_query', ''))
            self.highlighted_text(65, y + row_height / 2 + 13, row['preview'], available, self.preview_font,
                                  self.bold_preview_font, '#DAE8FF' if selected else '#929BA9', row.get('match_query', ''))
            count = row['count']
            if count:
                label = str(count) if count <= 99 else '99+'
                badge_width = max(22, self.preview_font.measure(label) + 10)
                rounded(self, width - badge_width - 6, y + 3, width - 6, y + 25, 11, fill='#F34F5D', outline='')
                self.create_text(width - badge_width / 2 - 6, y + 14, text=label, fill='white', font=self.preview_font)
            if not selected:
                self.create_line(65, y + row_height - 2, width - 12, y + row_height - 2, fill='#DCE1E8')
            self.hit_rows.append((y, y + row_height, cid))
            y += row_height
        if not self.hit_rows:
            self.create_text(width / 2, 35, text=self.empty_text, fill='#929BA9', font=self.preview_font)
        self.configure(scrollregion=(0, 0, width, y + 3))

    def click(self, event):
        self.focus_set()
        cid = self.identifier_at(event.y)
        if cid:
            self.on_select(cid)

    def identifier_at(self, viewport_y):
        y = self.canvasy(viewport_y)
        for top, bottom, cid in self.hit_rows:
            if top <= y < bottom:
                return cid

    def highlighted_text(self, x, y, value, width, font, bold_font, color, query):
        found = match_spans(value, query) if query else []
        if found and font.measure(value[:found[0][0]]) > width * .45:
            value = '...' + value[max(0, found[0][0] - 3):]
        value = ellipsize(value, bold_font if query else font, max(1, width))
        spans = match_spans(value, query) if query else []
        cursor = 0
        for start, end in spans + [(len(value), len(value))]:
            plain = value[cursor:start]
            if plain:
                self.create_text(x, y, text=plain, font=font, fill=color, anchor='w')
                x += font.measure(plain)
            matched = value[start:end]
            if matched:
                length = bold_font.measure(matched)
                rounded(self, x - 1, y - 11, x + length + 1, y + 11, 3, fill='#FFF0B5', outline='')
                self.create_text(x, y, text=matched, font=bold_font, fill='#8B5A1F', anchor='w')
                x += length
            cursor = end

    def move_selection(self, direction):
        ids = [row[2] for row in self.hit_rows]
        if ids:
            index = ids.index(self.selected) if self.selected in ids else -1
            self.on_select(ids[max(0, min(len(ids) - 1, index + direction))])

    def exists(self, cid):
        return cid in self.rows

    def selection(self):
        return (self.selected,) if self.selected else ()

    def selection_set(self, cid):
        self.selected = cid
        self.draw()

    def item(self, cid, option=None, **kw):
        row = self.rows[cid]
        return row.get(option) if option else row


class MessageBubble(tk.Canvas):
    def __init__(self, parent, fill, background, populate, on_context, on_scroll, on_size):
        super().__init__(parent, bg=background, bd=0, highlightthickness=0, width=80, height=42)
        self.fill, self.fit_job, self.on_size = fill, None, on_size
        self.text = tk.Text(self, bg=fill, fg='#1C2941', font=('Microsoft YaHei UI', 10),
                            bd=0, highlightthickness=0, wrap='char', padx=0, pady=0,
                            width=1, height=1, cursor='xterm', exportselection=True)
        populate(self.text)
        # Populate uses the original styled-message renderer, which appends a newline.
        self.text.delete('end-2c', 'end-1c')
        self.content = self.text.get('1.0', 'end-1c')
        self.fonts = [tkfont.Font(self.text, font=self.text.cget('font'))]
        for tag in self.text.tag_names():
            font = self.text.tag_cget(tag, 'font')
            if font:
                self.fonts.append(tkfont.Font(self.text, font=font))
        self.char_widths = {}
        self.inner_width = 50
        self.maximum = None
        self.fit_signature = None
        self.text_geometry = None
        self.text.configure(state='disabled')
        self.window_id = self.create_window(12, 9, window=self.text, anchor='nw')
        self.bind('<Button-3>', on_context)
        self.text.bind('<Button-3>', on_context)
        self.bind('<MouseWheel>', on_scroll)
        self.text.bind('<MouseWheel>', on_scroll)
        self.text.bind('<Configure>', self.schedule_fit)
        self.bind('<Destroy>', self.cancel_fit)

    def resize(self, maximum):
        if self.maximum == maximum:
            return
        self.maximum = maximum
        natural = max((candidate.measure(line) for candidate in self.fonts for line in self.content.split('\n')), default=12)
        width = min(max(60, maximum), max(44, natural + 26))
        if int(self.cget('width')) != width:
            self.configure(width=width)
            self.inner_width = max(20, width - 24)
            self.itemconfigure(self.window_id, width=max(20, width - 24))
        self.schedule_fit()

    def schedule_fit(self, event=None):
        if event is not None:
            geometry = (event.width, event.height)
            if geometry == self.text_geometry:
                return
            self.text_geometry = geometry
        if self.fit_job is None:
            self.fit_job = self.after_idle(self.fit)

    def fit(self):
        self.fit_job = None
        signature = (self.content, self.inner_width)
        if signature == self.fit_signature:
            return
        self.fit_signature = signature
        # Tk's displaylines count can block for an unmapped embedded long Text.
        # Character wrapping keeps measurement deterministic, including long words.
        lines, used = 1, 0
        limit = max(1, self.inner_width - 2)
        for char in self.content:
            if char == '\n':
                lines, used = lines + 1, 0
                continue
            if char not in self.char_widths:
                self.char_widths[char] = max(font.measure(char) for font in self.fonts)
            char_width = self.char_widths[char]
            if char == '\t':
                char_width = max(1, self.fonts[0].measure(' ')) * 8
            if used and used + char_width > limit:
                lines, used = lines + 1, 0
            used += char_width
        default_height = max(1, self.fonts[0].metrics('linespace'))
        pixels = lines * max(font.metrics('linespace') for font in self.fonts)
        lines = max(1, (pixels + default_height - 1) // default_height)
        self.text.configure(height=lines)
        height = self.text.winfo_reqheight() + 18
        self.configure(height=height)
        self.delete('bubble')
        rounded(self, 0, 0, int(self.cget('width')), height, 10,
                fill=self.fill, outline='', tags='bubble')
        self.tag_lower('bubble')
        self.on_size(height)
        self.tag_lower('wallpaper')

    def set_backdrop(self, photo, x=0, y=0):
        item = getattr(self, 'backdrop_id', None)
        if photo is not None:
            if item is None:
                self.backdrop_id = self.create_image(x, y, image=photo, anchor='nw', tags='wallpaper')
            else:
                if getattr(self, 'backdrop_photo', None) is not photo:
                    self.itemconfigure(item, image=photo)
                self.coords(item, x, y)
            self.backdrop_photo = photo
            self.tag_lower('wallpaper')
        else:
            if item is not None:
                self.itemconfigure(item, image='')
            self.backdrop_photo = None

    def cancel_fit(self, event=None):
        if self.fit_job is not None:
            self.after_cancel(self.fit_job)
            self.fit_job = None

    def destroy(self):
        self.cancel_fit()
        # Release Tcl resources on the GUI thread rather than a later network-thread GC.
        self.fonts.clear()
        self.backdrop_photo = None
        super().destroy()


class ScrollingTitle(tk.Canvas):
    """Pan a left-aligned title only when the rendered text exceeds the viewport."""
    def __init__(self, parent, title, background, foreground):
        font = tkfont.Font(root=parent, family="Microsoft YaHei UI", size=19, weight="bold")
        height = font.metrics("linespace") + 6
        super().__init__(parent, bg=background, height=height, width=1, highlightthickness=0, bd=0)
        self.title_font = font
        self.text_id = self.create_text(2, height / 2, text=title, anchor="w", font=font, fill=foreground)
        self.full_width = self.bbox(self.text_id)[2] + 2
        self.offset = 0
        self.direction = 1
        self.timer = None
        self.bind("<Configure>", self.reset)
        self.bind("<Map>", self.reset)
        self.bind("<Unmap>", self.cancel)
        self.bind("<Destroy>", self.cancel)

    def cancel(self, event=None):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None

    def reset(self, event=None):
        self.cancel()
        self.move(self.text_id, self.offset, 0)
        self.offset, self.direction = 0, 1
        if self.winfo_ismapped() and self.full_width > self.winfo_width():
            self.timer = self.after(950, self.step)

    def step(self):
        self.timer = None
        limit = self.full_width - self.winfo_width()
        if limit <= 0:
            self.reset()
            return
        offset = max(0, min(limit, self.offset + self.direction))
        self.move(self.text_id, self.offset - offset, 0)
        self.offset = offset
        at_edge = offset in (0, limit)
        if at_edge:
            self.direction *= -1
        self.timer = self.after(950 if at_edge else 25, self.step)


class PrivateAlert:
    """One non-modal popup per client. New private messages replace its preview."""
    def __init__(self, root, open_chat, translate=lambda text, **values: text.format(**values)):
        self.root = root
        self.tr = translate
        self.open_chat = open_chat
        self.window = None
        self.cid = None
        self.timer = None

    def show(self, cid, sender, message):
        if self.window is None:
            win = self.window = tk.Toplevel(self.root)
            win.withdraw()
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            box = tk.Frame(win, bg="white", highlightbackground="#BAC5DB", highlightthickness=1, padx=14, pady=10)
            box.pack(fill="both", expand=True)
            self.title = tk.Label(box, bg="white", fg="#243750", font=("Microsoft YaHei UI", 10, "bold"), anchor="w")
            self.title.pack(fill="x")
            self.preview = tk.Label(box, bg="white", fg="#42536D", anchor="w", justify="left", wraplength=280)
            self.preview.pack(fill="x", pady=5)
            actions = tk.Frame(box, bg="white")
            actions.pack(fill="x")
            RoundedButton(actions, text=self.tr('查看私聊'), command=self.open, bg='#E9EEFF').pack(side='right')
            RoundedButton(actions, text=self.tr('关闭'), command=self.dismiss, bg='white').pack(side='right', padx=6)
        self.cid = cid
        self.title.configure(text=self.tr('{name} 发来私信', name=sender))
        snippet = " ".join(message.split())
        self.preview.configure(text=snippet[:64] + ("…" if len(snippet) > 64 else ""))
        self.window.update_idletasks()
        height = self.window.winfo_reqheight()
        width = max(self.window.winfo_reqwidth(), 310)
        x = max(0, self.window.winfo_screenwidth() - width - 24)
        y = max(0, self.window.winfo_screenheight() - height - 78)
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        self.window.deiconify()
        if self.timer is not None:
            self.root.after_cancel(self.timer)
        self.timer = self.root.after(6500, self.dismiss)

    def open(self):
        cid = self.cid
        self.dismiss()
        if cid:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
            self.open_chat(cid)

    def dismiss(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
        if self.window is not None:
            self.window.destroy()
        self.window = self.cid = self.timer = None
