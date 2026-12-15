"""Device language and endpoint/account-scoped UI preferences; never stores passwords."""
import hashlib
import json
import os
from pathlib import Path
import tempfile


DEFAULTS = dict(language='zh_CN', keep_pending=True, keep_history=True, pinned=[], hidden=[], backgrounds={})


class Preferences:
    def __init__(self, path=None):
        base = Path(os.getenv('LOCALAPPDATA') or Path.home() / '.local' / 'share') / 'AI-Chatroom'
        self.path = Path(path or os.getenv('CHATROOM_SETTINGS_PATH') or base / 'settings.json')
        self.data = {'language': 'zh_CN', 'accounts': {}}
        try:
            loaded = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict) and isinstance(loaded.get('accounts', {}), dict):
                self.data.update(loaded)
        except (OSError, ValueError):
            pass
        self.owner = None

    def bind(self, server, user_id):
        self.owner = json.dumps([server, user_id], ensure_ascii=False)
        return self.account()

    def account(self):
        defaults = {**DEFAULTS, 'pinned': [], 'hidden': [], 'backgrounds': {}, 'language': self.data.get('language', 'zh_CN')}
        saved = self.data.get('accounts', {}).get(self.owner, {}) if self.owner else {}
        result = {**defaults, **saved} if isinstance(saved, dict) else defaults
        for field in ('pinned', 'hidden'):
            result[field] = list(dict.fromkeys(value for value in result[field] if isinstance(value, str))) if isinstance(result[field], list) else []
        if not isinstance(result['backgrounds'], dict):
            result['backgrounds'] = {}
        for field in ('keep_pending', 'keep_history'):
            if not isinstance(result[field], bool):
                result[field] = True
        auto = result.get('auto_reply', {})
        auto = auto if isinstance(auto, dict) else {}
        result['auto_reply'] = dict(enabled=auto.get('enabled') is True,
            names=[name for name in auto.get('names', ['老板', '组长']) if isinstance(name, str) and name.strip()][:100]
                  if isinstance(auto.get('names', ['老板', '组长']), list) else ['老板', '组长'],
            contacts=[uid for uid in auto.get('contacts', []) if isinstance(uid, str)][:200]
                     if isinstance(auto.get('contacts', []), list) else [],
            content=auto.get('content', '好的，收到！') if isinstance(auto.get('content', ''), str) and auto.get('content', '').strip() else '好的，收到！')
        return result

    def update(self, **values):
        if self.owner is None:
            raise ValueError('Account scope is not bound')
        value = {**self.account(), **values}
        self.data.setdefault('accounts', {})[self.owner] = value
        self.save()
        return value

    def set_language(self, value):
        self.data['language'] = value
        if self.owner:
            self.data.setdefault('accounts', {}).setdefault(self.owner, {})['language'] = value
        self.save()

    def media_folder(self):
        if not self.owner:
            raise ValueError('Account scope is not bound')
        folder = self.path.parent / 'backgrounds' / hashlib.sha256(self.owner.encode()).hexdigest()[:24]
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix='settings-', suffix='.tmp', dir=self.path.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
                json.dump(self.data, output, ensure_ascii=False, indent=2)
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
