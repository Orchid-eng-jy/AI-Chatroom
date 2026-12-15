"""Original, code-rendered frosted-glass login backdrop (no downloaded assets)."""
import tkinter as tk
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk

TEAM = (('王子宇', '24347094'), ('黄锦源', '24347036'), ('钟鼎文', '24347126'),
        ('付应和', '24345013'), ('江秉城', '24347043'))


def glass_background(size):
    width, height = 1000, 700
    source = Image.new('RGB', (width, height), '#E7EDF6')
    draw = ImageDraw.Draw(source)
    draw.ellipse((-200, -180, 680, 500), fill='#B8D6F4')
    draw.ellipse((380, -180, 1150, 650), fill='#D8CFF0')
    draw.ellipse((-150, 300, 650, 1050), fill='#BBDDD5')
    draw.ellipse((680, 430, 1320, 1080), fill='#F0D9C8')
    source = source.filter(ImageFilter.GaussianBlur(100))
    return ImageOps.fit(source, size, method=Image.Resampling.LANCZOS).convert('RGBA')


class GlassLogin(tk.Canvas):
    def __init__(self, parent, app, scale):
        super().__init__(parent, bg='#E7EDF6', bd=0, highlightthickness=0)
        self.app, self.scale, self.job = app, scale, None
        self.form = tk.Frame(self, bg='#F6F8FC', padx=24, pady=22)
        self.form_id = self.create_window(0, 0, window=self.form, anchor='nw')
        self.bind('<Configure>', self.schedule)
        self.form.bind('<Configure>', self.schedule)
        self.bind('<Destroy>', self.cancel)

    def schedule(self, event=None):
        if self.job is not None:
            self.after_cancel(self.job)
        self.job = self.after(65, self.paint)

    def paint(self):
        self.job = None
        width, height = self.winfo_width(), self.winfo_height()
        if width < 100 or height < 100:
            return
        padding = round(32 * self.scale)
        form_width = min(round(450 * self.scale), max(370, width // 2 - 20))
        self.itemconfigure(self.form_id, width=form_width)
        form_height = self.form.winfo_reqheight()
        left = width - form_width - padding * 2
        top = max(padding, (height - form_height) // 2)
        background = glass_background((width, height))
        bounds = (left - 18, top - 18, left + form_width + 18, top + form_height + 18)
        mask = Image.new('L', (width, height))
        ImageDraw.Draw(mask).rounded_rectangle(bounds, radius=26, fill=180)
        frost = background.filter(ImageFilter.GaussianBlur(24))
        frost = Image.blend(frost, Image.new('RGBA', frost.size, 'white'), .65)
        background.paste(frost, (0, 0), mask)
        draw = ImageDraw.Draw(background)
        draw.rounded_rectangle(bounds, radius=26, outline='#FFFFFF', width=2)
        draw.rounded_rectangle((bounds[0] - 1, bounds[1] - 1, bounds[2] + 1, bounds[3] + 1), radius=27, outline='#DBE4F0', width=1)
        self.photo = ImageTk.PhotoImage(background, master=self)
        self.delete('decoration')
        self.create_image(0, 0, image=self.photo, anchor='nw', tags='decoration')
        self.tag_lower('decoration')
        x = padding * 1.5
        content_width = max(150, left - x - padding)
        self.create_image(x, padding * 1.5, image=self.app.app_icon_images['large'], anchor='nw', tags='decoration')
        self.create_text(x, padding * 1.5 + 90, text='AI-Chatroom', anchor='nw', fill='#263B59', font=('Microsoft YaHei UI', 29, 'bold'), tags='decoration')
        self.create_text(x, padding * 1.5 + 150, text=self.app.tr('小组群聊与私聊'), anchor='nw', fill='#51627D', font=('Microsoft YaHei UI', 12), width=content_width, tags='decoration')
        team_y = max(padding * 1.5 + 230, height - 290 * self.scale)
        self.create_text(x, team_y, text=self.app.tr('团队成员'), anchor='nw', fill='#435874', font=('Microsoft YaHei UI', 11, 'bold'), tags='decoration')
        for index, (name, number) in enumerate(TEAM):
            self.create_text(x, team_y + (35 + index * 30) * self.scale, text=f'{name}  {number}',
                             anchor='nw', fill='#435874', font=('Microsoft YaHei UI', 11), tags='decoration')
        self.coords(self.form_id, left, top)
        self.tag_raise(self.form_id)
        if form_height + padding * 2 > height:
            root = self.app.root
            target = min(root.winfo_screenheight() - 90, form_height + padding * 2)
            if target > root.winfo_height():
                root.geometry(f'{root.winfo_width()}x{target}')

    def cancel(self, event=None):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        self.photo = None
