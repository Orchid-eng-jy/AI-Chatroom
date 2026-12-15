"""Canvas-backed transcript with the existing Text data API and real per-chat wallpaper."""
import tkinter as tk
from bisect import bisect_right
from tkinter import font as tkfont
from pathlib import Path
from PIL import Image, ImageOps, ImageTk

from .chat_widgets import MessageBubble, WheelScroller


class Caption:
    def __init__(self, row, text):
        self.row, self.text = row, text

    def configure(self, **options):
        text = options.get('text', self.text)
        if text != self.text:
            self.text = text
            self.row.layout()

    def winfo_reqheight(self):
        bbox = self.row.bbox('caption')
        return bbox[3] - bbox[1] if bbox else 18


class MessageRow(tk.Canvas):
    def __init__(self, parent, *, width, background, mine, header, photo, on_avatar, populate, on_context, on_scroll):
        super().__init__(parent, width=width, height=80, bg=background, bd=0, highlightthickness=0)
        self.mine, self.photo, self.on_layout = mine, photo, None
        self.layout_signature = None
        self.caption = Caption(self, header)
        self.patch = None
        self.patch_photo = None
        self.avatar_id = self.create_image(0, 0, anchor='n', image=photo) if photo else None
        if photo:
            self.tag_bind(self.avatar_id, '<Button-1>', on_avatar)
            self.tag_bind(self.avatar_id, '<Enter>', lambda e: self.configure(cursor='hand2'))
            self.tag_bind(self.avatar_id, '<Leave>', lambda e: self.configure(cursor='arrow'))
        self.bubble = MessageBubble(self, '#DCE9FB' if mine else '#E6E8EC', background,
                                    populate, on_context, on_scroll, self.bubble_sized)
        self.bubble_id = self.create_window(0, 0, window=self.bubble, anchor='nw')
        self.bind('<Configure>', self.layout)
        self.bind('<MouseWheel>', on_scroll)
        self.bind('<Button-3>', on_context)
        self.layout()

    def bubble_sized(self, height):
        self.layout(bubble_height=height)

    def layout(self, event=None, bubble_height=None, row_width=None):
        width = row_width or getattr(self, 'flow_width', None) or int(self.cget('width'))
        signature = (width, self.caption.text, bubble_height or int(self.bubble.cget('height')))
        # Canvas window movement emits Configure too. Scrolling must not trigger
        # text measurement and a full transcript reflow for every visible row.
        if signature == self.layout_signature:
            return
        self.layout_signature = signature
        self.delete('caption')
        x = width - 43 if self.mine else 43 if self.photo else 0
        anchor = 'ne' if self.mine else 'nw'
        self.create_text(x, 0, text=self.caption.text, anchor=anchor,
                         width=max(100, int(width * .8)), justify='right' if self.mine else 'left',
                         font=('Microsoft YaHei UI', 8), fill='#7C899B', tags='caption')
        if self.avatar_id:
            self.coords(self.avatar_id, width - 16 if self.mine else 16, 2)
        caption_height = self.caption.winfo_reqheight()
        self.bubble_y = caption_height + 6
        self.bubble.resize(max(80, int((width - 55) * .84)))
        self.coords(self.bubble_id, x, self.bubble_y)
        self.itemconfigure(self.bubble_id, anchor=anchor)
        self.bubble_x = x - int(self.bubble.cget('width')) if self.mine else x
        height = max(46, (bubble_height or self.bubble.winfo_reqheight()) + self.bubble_y + 14)
        if int(self.cget('height')) != height:
            self.configure(height=height)
        if self.on_layout:
            self.on_layout()

    def set_patch(self, photo, x=0, y=0):
        if photo is None:
            if self.patch is not None:
                self.itemconfigure(self.patch, image='')
            self.patch_photo = None
            self.bubble.set_backdrop(None)
            return
        if self.patch is None:
            self.patch = self.create_image(x, y, anchor='nw', image=photo, tags='wallpaper')
            self.tag_lower('wallpaper')
        elif self.patch_photo is not photo:
            self.itemconfigure(self.patch, image=photo)
        self.patch_photo = photo
        self.coords(self.patch, x, y)
        # Every canvas clips the same viewport texture. Scrolling only changes
        # coordinates; it never crops images or allocates per-message PhotoImages.
        self.bubble.set_backdrop(photo, x - int(self.bubble_x), y - self.bubble_y)

    def destroy(self):
        self.patch_photo = None
        self.photo = None
        super().destroy()


class ChatTranscript(tk.Text):
    """Text retains searchable/accessibility data; the canvas renders selectable bubble text."""
    def __init__(self, parent, **options):
        self.surface = None
        self.scroll_callback = None
        super().__init__(parent, **options)
        self.surface = tk.Canvas(self, bg=options.get('bg', '#F5F6F8'), bd=0,
                                 highlightthickness=0, yscrollincrement=24)
        self.surface.place(x=0, y=0, relwidth=1, relheight=1)
        self.surface.configure(yscrollcommand=self.scroll_changed)
        self.segments, self.row_items = [], {}
        self.flow_job, self.paint_job = None, None
        self.wallpaper_signature = None
        self.wallpaper_source = None
        self.wallpaper_image = None
        self.wallpaper_photo = None
        self.bottom_requested = False
        self.visible_rows = set()
        self.ordered_rows, self.row_bottoms = [], []
        self.surface_size = None
        self.layout_revision = 0
        self.paint_signature = None
        self.surface.bind('<Configure>', self.surface_resized)
        self.wheel_scroller = WheelScroller(self.surface, on_move=self.paint_now)
        self.surface.bind('<MouseWheel>', self.on_mousewheel)
        self.bind('<Destroy>', self.cancel_jobs, add='+')

    def configure(self, cnf=None, **options):
        values = dict(cnf or {}, **options)
        if 'yscrollcommand' in values:
            self.scroll_callback = values.pop('yscrollcommand')
        if values:
            super().configure(**values)

    config = configure

    def delete(self, first, last=None):
        super().delete(first, last)
        if self.surface is not None and str(first) == '1.0':
            self.surface.delete('timeline')
            self.row_items = {}
            self.segments = []
            self.visible_rows.clear()
            self.schedule_flow()

    def insert(self, index, chars, *tags):
        super().insert(index, chars, *tags)
        names = tags[0] if tags and isinstance(tags[0], (tuple, list)) else tags
        if isinstance(names, str):
            names = (names,)
        if 'system' in names or 'empty' in names:
            self.segments.append(('notice', str(chars).strip()))
            self.schedule_flow()

    def window_create(self, index, **options):
        row = options['window']
        row.on_layout = self.schedule_flow
        item = self.surface.create_window(20, 0, window=row, anchor='nw', tags='timeline')
        self.row_items[str(row)] = item
        self.segments.append(('row', row))
        self.schedule_flow()

    def window_configure(self, index, cnf=None, **options):
        item = self.row_items.get(str(index))
        if item is not None:
            if options.get('window') == '':
                self.surface.itemconfigure(item, window='')
            return
        return super().window_configure(index, cnf, **options)

    def schedule_flow(self):
        if self.flow_job is None:
            self.flow_job = self.after_idle(self.flow)

    def flow(self):
        self.flow_job = None
        self.layout_revision += 1
        self.surface.delete('notice')
        width = max(240, self.surface.winfo_width() - 40)
        y = 16
        self.ordered_rows, self.row_bottoms = [], []
        for kind, value in self.segments:
            if kind == 'notice':
                item = self.surface.create_text(width / 2 + 20, y, text=value, width=width,
                    anchor='n', fill='#8994A3', font=('Microsoft YaHei UI', 9), tags=('notice', 'timeline'))
                bbox = self.surface.bbox(item)
                y += (bbox[3] - bbox[1] if bbox else 20) + 18
            elif value.winfo_exists():
                item = self.row_items.get(str(value))
                if item is not None:
                    if getattr(value, 'flow_width', None) != width:
                        value.flow_width = width
                        value.configure(width=width)
                        value.layout(row_width=width)
                    self.surface.coords(item, 20, y)
                    self.surface.itemconfigure(item, width=width, height=int(value.cget('height')))
                    value.timeline_y = y
                    y += int(value.cget('height'))
                    self.ordered_rows.append(value)
                    self.row_bottoms.append(y)
        self.surface.configure(scrollregion=(0, 0, width + 40, max(y + 10, self.surface.winfo_height())))
        if self.bottom_requested:
            self.surface.yview_moveto(1)
            self.bottom_requested = False
        self.schedule_paint()

    def yview(self, *args):
        if args:
            self.wheel_scroller.cancel()
        result = self.surface.yview(*args)
        if args:
            self.paint_now()
        return result

    def yview_scroll(self, number, what):
        self.wheel_scroller.cancel()
        result = self.surface.yview_scroll(number * 24 if what == 'units' else number, what)
        self.paint_now()
        return result

    def yview_moveto(self, fraction):
        self.wheel_scroller.cancel()
        result = self.surface.yview_moveto(fraction)
        self.paint_now()
        return result

    def on_mousewheel(self, event):
        return self.wheel_scroller.wheel(event)

    def see(self, index):
        if index == 'end':
            self.wheel_scroller.cancel()
            self.bottom_requested = True
            self.schedule_flow()

    def scroll_changed(self, first, last):
        if self.scroll_callback:
            if callable(self.scroll_callback):
                self.scroll_callback(first, last)
            else:
                self.tk.call(self.scroll_callback, first, last)
        self.schedule_paint()

    def surface_resized(self, event=None):
        size = (self.surface.winfo_width(), self.surface.winfo_height())
        if size == self.surface_size:
            return
        self.surface_size = size
        self.prepare_wallpaper()
        self.schedule_flow()

    def set_wallpaper(self, path):
        try:
            signature = (path, Path(path).stat().st_mtime_ns) if path else None
        except OSError:
            signature = None
        if signature == self.wallpaper_signature:
            return
        self.wallpaper_signature = signature
        self.wallpaper_source = None
        if signature:
            try:
                with Image.open(path) as source:
                    self.wallpaper_source = source.convert('RGBA')
            except (OSError, ValueError, Image.DecompressionBombError):
                self.wallpaper_signature = None
        self.prepare_wallpaper()

    def prepare_wallpaper(self):
        width, height = self.surface.winfo_width(), self.surface.winfo_height()
        self.surface.delete('background')
        if self.wallpaper_source is not None and width > 1 and height > 1:
            self.wallpaper_image = ImageOps.fit(self.wallpaper_source, (width, height), method=Image.Resampling.LANCZOS)
            # A light veil keeps system captions readable over busy photos.
            self.wallpaper_image = Image.blend(self.wallpaper_image, Image.new('RGBA', (width, height), 'white'), .15)
            self.wallpaper_photo = ImageTk.PhotoImage(self.wallpaper_image, master=self)
            self.surface.create_image(0, self.surface.canvasy(0), image=self.wallpaper_photo, anchor='nw', tags='background')
            self.surface.tag_lower('background')
        else:
            self.wallpaper_image = None
            self.wallpaper_photo = None
            for kind, row in self.segments:
                if kind == 'row' and row.winfo_exists():
                    row.set_patch(None)
        self.schedule_paint()

    def schedule_paint(self):
        if self.paint_job is None:
            self.paint_job = self.after_idle(self.paint_wallpaper)

    def paint_now(self):
        if self.paint_job is not None:
            self.after_cancel(self.paint_job)
            self.paint_job = None
        self.paint_wallpaper()

    def paint_wallpaper(self):
        self.paint_job = None
        if self.wallpaper_image is None:
            return
        top = self.surface.canvasy(0)
        signature = (top, self.surface_size, self.layout_revision, str(self.wallpaper_photo))
        if signature == self.paint_signature:
            return
        self.paint_signature = signature
        self.surface.coords('background', 0, top)
        height = self.surface.winfo_height()
        visible = set()
        start = bisect_right(self.row_bottoms, top)
        for row in self.ordered_rows[start:]:
            y = int(row.timeline_y - top)
            if y >= height:
                break
            if row.winfo_exists():
                row.set_patch(self.wallpaper_photo, -20, -y)
                visible.add(row)
        for row in self.visible_rows - visible:
            if row.winfo_exists():
                row.set_patch(None)
        self.visible_rows = visible

    def cancel_jobs(self, event=None):
        for field in ('flow_job', 'paint_job'):
            identifier = getattr(self, field)
            if identifier is not None:
                self.after_cancel(identifier)
                setattr(self, field, None)
        self.wallpaper_photo = None
