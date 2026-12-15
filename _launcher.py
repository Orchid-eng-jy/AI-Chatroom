"""Release entry point. Existing application files are copied without changes."""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
PYTHON = ROOT / 'runtime' / 'python.exe'


def command(*args):
    return [str(PYTHON), '-B', '-s', *args]


def environment():
    env = os.environ.copy()
    runtime = ROOT / 'runtime'
    env.update(PYTHONHOME=str(runtime), PYTHONPATH='', PYTHONNOUSERSITE='1',
               PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', PYTHONIOENCODING='utf-8',
               TCL_LIBRARY=str(runtime / 'Library' / 'lib' / 'tcl8.6'),
               TK_LIBRARY=str(runtime / 'Library' / 'lib' / 'tk8.6'),
               CHATROOM_DB_PATH=str(ROOT / 'data' / 'chatroom.db'),
               CHATROOM_OUTBOX_PATH=str(ROOT / 'data' / 'client' / 'outbox.sqlite3'),
               CHATROOM_SETTINGS_PATH=str(ROOT / 'data' / 'client' / 'settings.json'))
    env['PATH'] = str(runtime) + os.pathsep + str(runtime / 'DLLs') + os.pathsep + env.get('PATH', '')
    return env


def check_runtime():
    import ssl
    import sqlite3
    import tkinter as tk
    import PIL
    from PIL import Image, ImageTk
    import pypinyin
    root = tk.Tk()
    root.withdraw()
    image = Image.open(ROOT / 'client' / 'assets' / 'app_icon.png').convert('RGBA')
    photo = ImageTk.PhotoImage(image, master=root)
    assert photo.width() == image.width
    assert pypinyin.lazy_pinyin('聊天室') == ['liao', 'tian', 'shi']
    with sqlite3.connect(':memory:') as connection:
        assert connection.execute('select 1').fetchone()[0] == 1
    ssl.create_default_context()
    root.destroy()
    print(f'运行环境检查通过：Python {sys.version.split()[0]} / Tk {tk.TkVersion} / Pillow {PIL.__version__} / pypinyin {pypinyin.__version__}')
    return 0


def main():
    parser = argparse.ArgumentParser(description='AI-Chatroom 便携发布版')
    modes = parser.add_mutually_exclusive_group()
    for name, description in [('server', '仅启动服务端'), ('client', '仅启动客户端'),
                              ('proxy', '启动 TCP 拆包演示代理'), ('demo', '打开本地界面演示'),
                              ('check', '检查随包运行环境')]:
        modes.add_argument('--' + name, action='store_true', help=description)
    args = parser.parse_args()
    if args.check:
        return check_runtime()
    env = environment()
    (ROOT / 'data' / 'client').mkdir(parents=True, exist_ok=True)
    if args.server:
        return subprocess.call(command('-m', 'server.main'), cwd=ROOT, env=env)
    if args.proxy:
        return subprocess.call(command(str(ROOT / 'tools' / 'tcp_fragment_proxy.py')), cwd=ROOT, env=env)
    if args.client or args.demo:
        return subprocess.call(command('-m', 'client', *(['--demo'] if args.demo else [])), cwd=ROOT, env=env)

    try:
        with socket.socket() as probe:
            probe.bind(('0.0.0.0', 8888))
    except OSError:
        print('端口 8888 已被占用，请先关闭正在运行的旧服务端，再重新双击「一键启动.cmd」。')
        print('若需要连接现有服务端，请双击「启动客户端.cmd」，并在登录页确认连接设置。')
        return 1

    log_path = ROOT / 'data' / 'server.log'
    print('正在启动服务端；关闭本次打开的主客户端后，随同启动的服务端也会退出。')
    print(f'服务端日志：{log_path}')
    with log_path.open('a', encoding='utf-8') as log:
        server = subprocess.Popen(command('-m', 'server.main'), cwd=ROOT, env=env,
                                  stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 20
            while True:
                if server.poll() is not None:
                    raise RuntimeError('服务端启动失败，请查看 data/server.log。')
                try:
                    with socket.create_connection(('127.0.0.1', 8888), timeout=0.25):
                        break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('服务端启动超时，请查看 data/server.log。')
                    time.sleep(0.1)
            if server.poll() is not None:
                raise RuntimeError('服务端已退出，请查看 data/server.log。')
            return subprocess.call(command('-m', 'client'), cwd=ROOT, env=env)
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError) as error:
        print(f'启动失败：{error}')
        raise SystemExit(1)
