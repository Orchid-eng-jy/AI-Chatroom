"""Local avatar rendering; group members are supplied in server join order."""
import base64
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageTk


GROUP_ROWS = {1: (1,), 2: (2,), 3: (1, 2), 4: (2, 2), 5: (2, 3),
              6: (3, 3), 7: (1, 3, 3), 8: (2, 3, 3), 9: (3, 3, 3)}
COLORS = ('#6C63FF', '#36A39B', '#EE8A5B', '#E5B84A', '#5B8DEF', '#D46A92',
          '#7A9E56', '#A46BD5', '#4BA3C7', '#C98262', '#68769F', '#55A86B')


class AvatarFactory:
    def __init__(self, root):
        self.root, self.cache = root, {}

    def signature(self, profile):
        return (profile.get('id', profile.get('user_id')), profile.get('name', profile.get('display_name', '')),
                profile.get('avatar_key'), profile.get('avatar_type'), hash(profile.get('avatar_data') or ''))

    def image(self, profile, size):
        scale = 3
        pixels = size * scale
        if profile.get('avatar_type') == 'upload' and profile.get('avatar_data'):
            try:
                with Image.open(io.BytesIO(base64.b64decode(profile['avatar_data'], validate=True))) as source:
                    image = ImageOps.fit(source.convert('RGBA'), (pixels, pixels), method=Image.Resampling.LANCZOS)
            except (ValueError, OSError):
                image = None
        else:
            image = None
        if image is None:
            key = profile.get('avatar_key') or 'avatar_1'
            try:
                index = int(key.rsplit('_', 1)[-1]) - 1
            except ValueError:
                index = 0
            image = Image.new('RGBA', (pixels, pixels), COLORS[index % len(COLORS)])
            name = profile.get('display_name') or profile.get('name') or profile.get('username') or '友'
            font_path = Path('C:/Windows/Fonts/msyh.ttc')
            font = ImageFont.truetype(str(font_path), max(9, pixels // 2)) if font_path.exists() else ImageFont.load_default()
            ImageDraw.Draw(image).text((pixels / 2, pixels / 2), name[:1], font=font, fill='white', anchor='mm')
        mask = Image.new('L', (pixels, pixels))
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, pixels - 1, pixels - 1), radius=pixels // 5, fill=255)
        image.putalpha(mask)
        return image.resize((size, size), Image.Resampling.LANCZOS)

    def photo(self, profile, size=40):
        key = ('user', size, self.signature(profile))
        if key not in self.cache:
            self.cache[key] = ImageTk.PhotoImage(self.image(profile, size), master=self.root)
        return self.cache[key]

    def group(self, profiles, size=44):
        profiles = profiles[:9]
        key = ('group', size, tuple(self.signature(p) for p in profiles))
        if key not in self.cache:
            pixels, gap = size * 3, 4
            canvas = Image.new('RGBA', (pixels, pixels), '#DCE2E9')
            rows = GROUP_ROWS.get(len(profiles), (1,))
            cell = (pixels - gap * (max(rows) + 1)) // max(rows)
            y = (pixels - (cell + gap) * len(rows) + gap) // 2
            index = 0
            for count in rows:
                x = (pixels - (cell + gap) * count + gap) // 2
                for _ in range(count):
                    if index < len(profiles):
                        tile = self.image(profiles[index], cell)
                        canvas.alpha_composite(tile, (x, y))
                    x += cell + gap
                    index += 1
                y += cell + gap
            if not profiles:
                canvas = self.image({'name': '群', 'avatar_key': 'avatar_11'}, pixels)
            mask = Image.new('L', (pixels, pixels))
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, pixels - 1, pixels - 1), radius=20, fill=255)
            canvas.putalpha(mask)
            self.cache[key] = ImageTk.PhotoImage(canvas.resize((size, size), Image.Resampling.LANCZOS), master=self.root)
        return self.cache[key]
