#!/usr/bin/env bash
# Ubuntu 22.04+, existing Conda environment and user-installed Ollama.
# Usage: bash tools/setup_local_llm.sh [setup|start|stop|status|check|logs]
# Optional first-setup overrides:
# CHATROOM_GPU=1 CHATROOM_MODEL=qwen2.5:14b bash tools/setup_local_llm.sh
set -Eeuo pipefail

if [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    cat <<'HELP'
Usage: bash tools/setup_local_llm.sh [setup|start|stop|status|check|logs]
  setup   Install project dependencies, download model, test, start (default).
  start   Start with saved settings; test before starting the chat server.
  stop    Stop only the processes recorded by this script; keep all data.
  status  Show process, model and endpoint information.
  check   Test the project model adapter and a local tool round trip.
  logs    Print the last 40 lines of both service logs.

First-setup overrides (saved for later runs):
  CHATROOM_CONDA_ENV    default: ai-chatroom
  CHATROOM_GPU          default: CUDA_VISIBLE_DEVICES, or GPU 1 (one GPU)
  CHATROOM_MODEL        default: qwen2.5:7b
  CHATROOM_OLLAMA_PORT  default: 11435 (independent of an existing 11434)
  CHATROOM_OLLAMA_BIN   optional: full path to the installed ollama binary
  CHATROOM_MODELS_DIR   default: PROJECT/data/local-llm/models
  CHATROOM_PROJECT_DIR  default: script's parent project, or the known Ubuntu path
  CHATROOM_RUNTIME_DIR  default: PROJECT/data/local-llm

To change saved model/GPU/port, stop first, then run setup with overrides.
No sudo, system service, model migration or GUI startup is performed.
HELP
    exit 0
fi

[[ "$(uname -s)" == "Linux" ]] || { echo 'Please run this script on Ubuntu.' >&2; exit 1; }
[[ "${EUID}" -ne 0 ]] || { echo 'Run as your normal user, without sudo.' >&2; exit 1; }

task_conda_env="${CHATROOM_CONDA_ENV:-ai-chatroom}"
task_conda="${CONDA_EXE:-}"
if [[ "${CONDA_DEFAULT_ENV:-}" == "$task_conda_env" && -x "${CONDA_PREFIX:-}/bin/python" ]]; then
    task_python="$CONDA_PREFIX/bin/python"
else
    if [[ ! -x "$task_conda" ]]; then
        task_conda="$(command -v conda || true)"
    fi
    if [[ ! -x "$task_conda" ]]; then
        for task_candidate in "$HOME/anaconda3/bin/conda" "$HOME/miniconda3/bin/conda" "$HOME/miniforge3/bin/conda"; do
            if [[ -x "$task_candidate" ]]; then task_conda="$task_candidate"; break; fi
        done
    fi
    [[ -x "$task_conda" ]] || { echo 'Conda not found. Activate ai-chatroom, then run again.' >&2; exit 1; }
    task_python="$("$task_conda" run --no-capture-output -n "$task_conda_env" python -c 'import sys; print(sys.executable)')"
fi
[[ -x "$task_python" ]] || { echo "Python not found in Conda environment: $task_conda_env" >&2; exit 1; }
export CHATROOM_BOOTSTRAP_SCRIPT
CHATROOM_BOOTSTRAP_SCRIPT="$(readlink -f -- "${BASH_SOURCE[0]}")"
export CHATROOM_BOOTSTRAP_CONDA_ENV="$task_conda_env"

exec "$task_python" - "$@" <<'PY'
import asyncio
import csv
import fcntl
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit('Python 3.10 or newer is required.')
os.umask(0o077)
command = sys.argv[1] if len(sys.argv) > 1 else 'setup'
if len(sys.argv) > 2 or command not in {'setup', 'start', 'stop', 'status', 'check', 'logs'}:
    sys.exit('Unknown command. Run with --help.')
script = Path(os.environ['CHATROOM_BOOTSTRAP_SCRIPT'])
default_project = script.parent.parent
if not (default_project / 'server/main.py').is_file():
    default_project = Path('/mnt/disk3.8-1/huangjy/projects/AI-Chatroom-main')
project = Path(os.environ.get('CHATROOM_PROJECT_DIR', default_project)).expanduser().resolve()
runtime = Path(os.environ.get('CHATROOM_RUNTIME_DIR', project / 'data/local-llm')).expanduser().resolve()
settings = runtime / 'settings.json'
created = []
http = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def say(message):
    print(message, flush=True)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def atomic_write(path, content):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(content, encoding='utf-8')
    temporary.replace(path)


def process_stamp(pid):
    try:
        proc = Path(f'/proc/{pid}')
        if proc.stat().st_uid != os.getuid():
            return None
        fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z':
            return None
        return [Path('/proc/sys/kernel/random/boot_id').read_text().strip(), fields[19]]
    except (OSError, IndexError):
        return None


def owned_pid(name):
    try:
        record = json.loads((runtime / f'{name}.pid.json').read_text())
        pid = int(record['pid'])
        if pid > 1 and process_stamp(pid) == record['stamp'] and record['stamp'] is not None:
            return pid
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def stop_one(name):
    pid = owned_pid(name)
    if pid:
        # Each process is started in its own session. Never kill a reused PID.
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGTERM)
                deadline = time.monotonic() + 10
                while owned_pid(name) and time.monotonic() < deadline:
                    time.sleep(0.2)
                if owned_pid(name):
                    os.killpg(pid, signal.SIGKILL)
            else:
                raise RuntimeError(f'{name}: unexpected process group; refused to stop it.')
        except ProcessLookupError:
            pass
        say(f'Stopped {name} (PID {pid}).')
    (runtime / f'{name}.pid.json').unlink(missing_ok=True)


def api(path, body=None, timeout=5):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url + path, data=data, headers={'Content-Type': 'application/json'})
    with http.open(request, timeout=timeout) as response:
        return json.load(response)


def ensure_free(port):
    with socket.socket() as sock:
        # Match the real servers: a closed connection in TIME_WAIT is not a listener.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(('127.0.0.1', port))
        except OSError as error:
            raise RuntimeError(f'Port {port} is occupied; no existing service was stopped. '
                               'Stop this script\'s services before changing settings, or inspect the listener.') from error


def launch(name, args, env):
    with (runtime / f'{name}.log').open('ab', buffering=0) as output:
        child = subprocess.Popen(args, cwd=project, env=env, stdin=subprocess.DEVNULL,
                                 stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
    stamp = process_stamp(child.pid)
    if stamp is None:
        child.wait()
        raise RuntimeError(f'{name} exited during startup; see {runtime / (name + ".log")}')
    atomic_write(runtime / f'{name}.pid.json', json.dumps({'pid': child.pid, 'stamp': stamp}))
    created.append(name)
    say(f'Started {name} (PID {child.pid}).')


def wait_ready(name, probe):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        require(owned_pid(name), f'{name} exited; inspect {runtime / (name + ".log")}')
        try:
            probe()
            return
        except (OSError, ValueError):
            time.sleep(0.5)
    raise RuntimeError(f'{name} did not become ready within 60 seconds; inspect its log.')


def check_disk(path, minimum_gib):
    path.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(path)
    free_gib = usage.free / 1024**3
    say(f'Storage: {path} | free {free_gib:.1f} GiB')
    require(free_gib >= minimum_gib, f'Not enough space at {path}: need at least {minimum_gib} GiB free.')
    require(not (path.stat().st_dev == Path('/').stat().st_dev and usage.used / usage.total >= .95),
            f'{path} is on a root filesystem that is at least 95% full. '
            'Set CHATROOM_RUNTIME_DIR / CHATROOM_MODELS_DIR to a data filesystem.')


def resolve_gpu(selection):
    require(',' not in selection and selection.strip(), 'Select one GPU index or UUID with CHATROOM_GPU.')
    output = subprocess.check_output(
        ['nvidia-smi', '--query-gpu=index,uuid,name,memory.free', '--format=csv,noheader,nounits'], text=True)
    for row in csv.reader(output.splitlines()):
        index, uuid, name, free = (part.strip() for part in row)
        if selection in {index, uuid}:
            say(f'GPU {index}: {name}, free {free} MiB, UUID {uuid}')
            return uuid
    raise RuntimeError(f'GPU {selection!r} not found. Check nvidia-smi -L.')


def make_env(gpu_uuid=None):
    env = os.environ.copy()
    for key in ('NO_PROXY', 'no_proxy'):
        env[key] = ','.join(filter(None, [env.get(key, ''), '127.0.0.1', 'localhost']))
    env.update(OLLAMA_HOST=f'127.0.0.1:{cfg["port"]}', OLLAMA_MODELS=cfg['models'],
               OLLAMA_CONTEXT_LENGTH='8192', OLLAMA_NUM_PARALLEL='1', OLLAMA_MAX_LOADED_MODELS='1',
               OLLAMA_KEEP_ALIVE='10m', OLLAMA_NO_CLOUD='1',
               AGENT_PROVIDER='openai', AGENT_API_BASE=url + '/v1', AGENT_API_KEY='ollama',
               AGENT_MODEL=cfg['model'], AGENT_MAX_TOKENS='4096',
               AGENT_MAX_ROUNDS='6', AGENT_MAX_TOOL_CALLS='12',
               AGENT_REQUEST_TIMEOUT='45', AGENT_TASK_TIMEOUT='120',
               PYTHONUNBUFFERED='1')
    if gpu_uuid:
        env['CUDA_VISIBLE_DEVICES'] = gpu_uuid
    return env


async def smoke_test():
    # Exercise the repository's real HTTP adapter, including tool-result replay.
    sys.path.insert(0, str(project))
    from server.agent.config import AgentConfig
    from server.agent.models import OpenAICompatibleModel, build_model
    model = build_model(AgentConfig.from_env())
    require(isinstance(model, OpenAICompatibleModel), 'Wrong adapter: local rule baseline selected.')
    say(f'Adapter: {type(model).__name__} | {model.endpoint} | {model.name}')
    messages = [
        {'role': 'system', 'content': 'Call local_echo with text ping. After the tool returns, '
         'reply with its text directly. Do not call the tool again.'},
        {'role': 'user', 'content': 'Please test local_echo now.'},
    ]
    tools = [{'type': 'function', 'function': {'name': 'local_echo', 'description': 'Echo a string.',
        'parameters': {'type': 'object', 'properties': {'text': {'type': 'string'}},
                       'required': ['text'], 'additionalProperties': False}}}]
    started = time.monotonic()
    first = await model.complete(messages, tools, timeout=20)
    require(len(first.tool_calls) == 1, 'Model did not issue exactly one structured tool call.')
    call = first.tool_calls[0]
    require(call.name == 'local_echo' and call.arguments == {'text': 'ping'} and not call.parse_error,
            f'Unexpected tool call: {call.name} {call.arguments}')
    # Execute the harmless local echo tool; do not touch the chat database.
    echoed = str(call.arguments['text'])
    messages.extend([
        {'role': 'assistant', 'content': first.text, 'tool_calls': first.tool_calls},
        {'role': 'tool', 'call_id': call.call_id, 'content': json.dumps({'text': echoed})},
    ])
    last = await model.complete(messages, tools, timeout=20)
    require(last.text.strip() and not last.tool_calls and 'ping' in last.text.lower(),
            'No valid final text after replaying the tool result.')
    elapsed = time.monotonic() - started
    require(elapsed < 40, f'Tool round trip took {elapsed:.1f}s, exceeding the current 40s task budget.')
    say(f'PASS: project adapter + local tool round trip ({elapsed:.1f}s): {last.text.strip()[:120]}')


def start_services(env):
    if not owned_pid('ollama'):
        ensure_free(cfg['port'])
        launch('ollama', [cfg['ollama'], 'serve'], env)
    wait_ready('ollama', lambda: api('/api/tags'))
    try:
        details = api('/api/show', {'model': cfg['model']})
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        say(f'Downloading {cfg["model"]} into {cfg["models"]} ...')
        subprocess.run([cfg['ollama'], 'pull', cfg['model']], env=env, check=True)
        details = api('/api/show', {'model': cfg['model']})
    require('tools' in details.get('capabilities', []),
            'Model does not advertise tool support. Use qwen2.5:7b and a current Ollama version.')
    say('Preloading model (first load can take a little longer) ...')
    api('/api/generate', {'model': cfg['model'], 'stream': False, 'keep_alive': '10m'}, timeout=180)
    loaded = api('/api/ps').get('models', [])
    loaded_name = cfg['model'] if ':' in cfg['model'] else cfg['model'] + ':latest'
    require(any(item.get('name') == loaded_name and item.get('size_vram', 0) > 0 for item in loaded),
            'Model was not loaded on GPU. Inspect ollama.log before continuing.')
    os.environ.update(env)
    asyncio.run(asyncio.wait_for(smoke_test(), timeout=45))
    if not owned_pid('chatroom'):
        ensure_free(chat_port)
        launch('chatroom', [sys.executable, '-m', 'server.main'], env)
    def tcp_probe():
        with socket.create_connection(('127.0.0.1', chat_port), timeout=2):
            pass
    wait_ready('chatroom', tcp_probe)


def print_logs():
    for name in ('ollama', 'chatroom'):
        path = runtime / f'{name}.log'
        say(f'--- {path} ---')
        if path.is_file():
            with path.open(errors='replace') as stream:
                say(''.join(deque(stream, maxlen=40)).rstrip())


try:
    require((project / 'server/main.py').is_file(), f'Project not found: {project}')
    runtime.mkdir(parents=True, exist_ok=True)
    lock = None
    if command in {'setup', 'start', 'stop', 'check'}:
        lock = (runtime / 'control.lock').open('a')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another setup/start/stop/check is running. Wait for it or interrupt it first.')
    saved = json.loads(settings.read_text()) if settings.is_file() else {}
    cfg = dict(saved)
    if command == 'setup':
        cfg.update({
            'gpu': os.environ.get('CHATROOM_GPU', saved.get('gpu', os.environ.get('CUDA_VISIBLE_DEVICES') or '1')),
            'model': os.environ.get('CHATROOM_MODEL', saved.get('model', 'qwen2.5:7b')),
            'port': int(os.environ.get('CHATROOM_OLLAMA_PORT', saved.get('port', 11435))),
            'models': str(Path(os.environ.get('CHATROOM_MODELS_DIR', saved.get('models', runtime / 'models'))).expanduser().resolve()),
            'conda_env': os.environ['CHATROOM_BOOTSTRAP_CONDA_ENV'],
            'python': sys.executable,
            'ollama': os.environ.get('CHATROOM_OLLAMA_BIN', saved.get('ollama', '')),
        })
        if not cfg['ollama']:
            cfg['ollama'] = next((str(p) for p in [Path.home() / '.local/bin/ollama',
                Path.home() / '.local/ollama', Path.home() / '.local/usr/bin/ollama']
                if p.is_file() and os.access(p, os.X_OK)), shutil.which('ollama') or '')
        require(not saved or cfg == saved or not any(owned_pid(name) for name in ('ollama', 'chatroom')),
                'Settings changed while a managed service is running. Run stop, then setup again.')
    elif command not in {'stop', 'logs'}:
        require(saved, 'No saved configuration. Run setup first.')
        require(cfg['python'] == sys.executable, 'Conda Python differs from saved settings. Activate the original environment.')

    if command == 'stop':
        stop_one('chatroom')
        stop_one('ollama')
        say('Models, database and logs have been kept.')
    elif command == 'logs':
        print_logs()
    else:
        require(1024 <= cfg['port'] <= 65535, 'Choose an Ollama port from 1024 to 65535.')
        url = f'http://127.0.0.1:{cfg["port"]}'
        sys.path.insert(0, str(project))
        from server.config import PORT as chat_port
        require(cfg['port'] != chat_port, 'Ollama and the chat server must use different ports.')
        if command in {'setup', 'start'}:
            check_disk(runtime, 1)
            check_disk(Path(cfg['models']), 15)
            require(Path(cfg['ollama']).is_file() and os.access(cfg['ollama'], os.X_OK),
                    'Ollama binary not found. Set CHATROOM_OLLAMA_BIN to its full path.')
            gpu_uuid = resolve_gpu(cfg['gpu'])
            env = make_env(gpu_uuid)
            for folder in ('tmp', 'pip-cache'):
                (runtime / folder).mkdir(exist_ok=True)
            env.update(TMPDIR=str(runtime / 'tmp'), PIP_CACHE_DIR=str(runtime / 'pip-cache'))
            if not owned_pid('ollama'):
                ensure_free(cfg['port'])
            if not owned_pid('chatroom'):
                ensure_free(chat_port)
            if command == 'setup':
                say(f'Using Python: {sys.executable}')
                subprocess.run([sys.executable, '-m', 'pip', 'install', '-r', str(project / 'requirements.txt')],
                               cwd=project, env=env, check=True)
                atomic_write(settings, json.dumps(cfg, indent=2) + '\n')
            exported = {key: value for key, value in env.items() if key.startswith('AGENT_')}
            exported.update(NO_PROXY=env['NO_PROXY'], no_proxy=env['no_proxy'])
            atomic_write(runtime / 'agent.env.sh', ''.join(f'export {key}={shlex.quote(value)}\n'
                                                         for key, value in exported.items()))
            start_services(env)
            say(f'READY: chat TCP port {chat_port}; Ollama {url}; model {cfg["model"]}.')
            say(f'Logs and settings: {runtime}')
            say(f'Manage: bash {shlex.quote(str(script))} status | check | logs | stop | start')
            say('Next: connect the GUI client and verify @Agent against real chat messages.')
        elif command == 'check':
            require(owned_pid('ollama'), 'Managed Ollama is stopped. Run start first.')
            os.environ.update(make_env())
            asyncio.run(asyncio.wait_for(smoke_test(), timeout=45))
        elif command == 'status':
            say(f'Python: {cfg["python"]}\nModel: {cfg["model"]}\nOllama: {url}\nChat TCP port: {chat_port}')
            say(f'Model storage: {cfg["models"]}\nRuntime: {runtime}')
            for name in ('ollama', 'chatroom'):
                pid = owned_pid(name)
                say(f'{name}: ' + (f'running (PID {pid})' if pid else 'stopped'))
            if owned_pid('ollama'):
                say('Loaded models: ' + json.dumps(api('/api/ps'), ensure_ascii=False))
except (Exception, KeyboardInterrupt) as error:
    say(f'ERROR: {error if not isinstance(error, KeyboardInterrupt) else "interrupted"}')
    for name in reversed(created):
        try:
            stop_one(name)
        except Exception as cleanup_error:
            say(f'Cleanup: {cleanup_error}')
    say(f'Inspect logs: bash {shlex.quote(str(script))} logs')
    sys.exit(1)
PY
