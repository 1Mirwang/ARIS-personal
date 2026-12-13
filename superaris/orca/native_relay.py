"""Launch the actual native agent in an Orca profile dedicated to one relay route."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from superaris import state
from superaris.orca import Orca, OrcaError
from superaris.platform import detached_process_options, FileLock
import routes
import effort


class RelayOrca(Orca):
    def __init__(self, project, profile_dir):
        super().__init__(project)
        self.profile_dir = profile_dir

    def _profile_environment(self):
        # Orca's trusted worker runs Electron as Node. Do not pass that mode
        # (or the calling profile's runtime routing) to another desktop.
        excluded = {'ELECTRON_RUN_AS_NODE', 'ORCA_ENVIRONMENT', 'ORCA_PAIRING_CODE', 'ORCA_REMOTE_PAIRING',
                    'ORCA_RUNTIME_SOURCE_ID', 'ORCA_RUNTIME_SOURCE_INCARNATION', 'ORCA_RUNTIME_SOURCE_PROFILE_PATH',
                    'ORCA_AGENT_SESSION_ID'}
        env = {key: value for key, value in os.environ.items() if key.upper() not in excluded}
        env['ORCA_USER_DATA_PATH'] = str(self.profile_dir)
        return env

    def call(self, *arguments, timeout=30):
        try:
            process = subprocess.run([self.binary, *arguments, '--json'], cwd=self.project, env=self._profile_environment(),
                                     capture_output=True, text=True, encoding='utf-8', timeout=timeout,
                                     creationflags=routes.HIDDEN)
            response = json.loads(process.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            raise OrcaError('独立 Orca 配置窗口没有返回启动结果。请先检查该窗口的标签页。') from error
        if process.returncode or not response.get('ok'):
            error = response.get('error') or {}
            raise OrcaError(error.get('message') or '独立 Orca 配置窗口拒绝了此操作。', response)
        return response


def _profile_dir(profile, model):
    identity = sha256(f'{profile.key}\0{profile.digest}\0{model}'.encode()).hexdigest()[:24]
    return routes.DATA / 'native-relays' / identity


def _command_for(agent):
    if agent == 'codex':
        npm = Path(os.environ['APPDATA']) / 'npm' / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai'
        bins = sorted(npm.glob('codex-win32-*/vendor/*/bin/codex.exe')) or sorted(
            npm.glob('codex-win32-*/vendor/*/codex/codex.exe'))
        if bins:
            return str(bins[0])
    command = shutil.which(f'{agent}.exe')
    if not command:
        candidate = Path.home() / '.local' / 'bin' / f'{agent}.exe'
        if candidate.is_file():
            command = str(candidate)
    if not command:
        raise ValueError(f'找不到可供 Orca 原生会话启动的 {agent} 可执行文件。')
    return command


def _start_desktop(client):
    # Orca handles a foreground second-instance launch by restoring and
    # focusing the desktop window for this exact user-data directory.
    executable = Path(client.binary).resolve().parents[2] / 'Orca.exe'
    if not executable.is_file():
        raise ValueError('找不到 Orca 桌面程序。')
    return subprocess.Popen([str(executable), f'--user-data-dir={client.profile_dir}'], cwd=executable.parent,
                            env=client._profile_environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, **detached_process_options())


def _open_profile(client):
    try:
        return client.ensure_ready()
    except OrcaError:
        pass
    desktop = _start_desktop(client)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            return client.ensure_ready()
        except OrcaError:
            exit_code = desktop.poll()
            if exit_code not in (None, 0):
                raise ValueError(f'中转专用 Orca 窗口启动失败（退出码 {exit_code}）。') from None
            time.sleep(1)
    raise ValueError('中转专用 Orca 窗口未就绪。请检查任务栏中是否有 Orca 停在首次启动页面。')


def _reveal_profile(client, ready):
    try:
        _start_desktop(client)
    except (OSError, ValueError):
        return False
    runtime = state.read(client.profile_dir / 'orca-runtime.json', {})
    if runtime.get('runtimeId') != ready['runtime']['runtimeId'] or not runtime.get('pid'):
        return False

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL('user32')
    foreground = user32.GetForegroundWindow
    foreground.restype = wintypes.HWND
    owner = user32.GetWindowThreadProcessId
    owner.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    process_id = wintypes.DWORD()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        window = foreground()
        if window and owner(window, ctypes.byref(process_id)) and process_id.value == runtime['pid']:
            return True
        time.sleep(0.15)
    return False


def launch(project, profile, model, progress, *, prompt='', title='', on_session=None):
    directory = _profile_dir(profile, model)
    directory.mkdir(parents=True, exist_ok=True)
    client = RelayOrca(project, directory)
    node = shutil.which('node.exe')
    if not node:
        raise ValueError('独立 Orca 窗口需要本机 Node.js 来传入启动配置。')
    route = directory / 'superaris-launch.json'
    helper = routes.PANEL / 'native_relay.py'
    command = subprocess.list2cmdline([sys.executable, '-X', 'utf8', '-B', str(helper), str(route)])
    unpacked = Path(client.binary).resolve().parents[1] / 'app.asar.unpacked' / 'out' / 'cli'
    with FileLock(directory / 'superaris-launch.lock'):
        launch_spec = {'profile': profile.key, 'digest': profile.digest, 'agent': profile.agent,
                       'model': model, 'executable': _command_for(profile.agent), 'endpoint': profile.endpoint}
        if state.read(route, {}) != launch_spec:
            state.write(route, launch_spec)
        progress('正在启动或连接中转专用 Orca 窗口…')
        ready = _open_profile(client)
        progress('正在配置线路并创建原生对话…')
        result = subprocess.run([node, str(routes.PANEL / 'native_relay_settings.cjs')], cwd=project,
                                input=json.dumps({'profile': str(directory), 'cli': str(unpacked),
                                                  'command': command, 'agent': profile.agent}),
                                env=client._profile_environment(), capture_output=True, encoding='utf-8',
                                timeout=30, creationflags=routes.HIDDEN)
        try:
            settings = json.loads(result.stdout)
        except ValueError as error:
            raise ValueError('无法配置独立 Orca 窗口的启动命令。') from error
        if result.returncode or not settings.get('ok'):
            raise ValueError(settings.get('error') or '独立 Orca 窗口拒绝了启动配置。')
        workspace = client.ensure_workspace()['worktreeId']
        args = ['agent', 'launch', '--agent', profile.agent, '--surface', 'chat', '--worktree',
                'id:' + workspace, '--model', model, '--focus']
        selected = effort.initial(profile.agent, model, profile.effort)
        if selected:
            args.extend(('--effort', 'none' if selected == 'off' else selected))
        if prompt:
            args.extend(('--prompt', prompt))
        result = client.call(*args, timeout=125)['result']
        outcome = result.get('outcome', {})
        if result.get('worktreeId') != workspace or outcome.get('kind') != 'structured' or not outcome.get('sessionId'):
            raise ValueError('Orca 未返回选定项目的原生会话。')
        if on_session:
            on_session(outcome['sessionId'], directory)
        if title:
            try:
                client.call('chat', 'rename', '--session', outcome['sessionId'], '--name', title)
            except OrcaError:
                pass
        progress('原生对话已创建，正在切换到对应 Orca 窗口…')
        revealed = _reveal_profile(client, ready)
        if selected:
            progress('正在核对对话框中的推理档位…')
            levels = [('none' if v == 'off' else v) for v in effort.levels(profile.agent, model)]
            try:
                verify = subprocess.run(
                    [node, str(routes.PANEL / 'native_relay_settings.cjs')], cwd=project,
                    input=json.dumps({'profile': str(directory), 'cli': str(unpacked), 'agent': profile.agent,
                                      'sessionId': outcome['sessionId'], 'model': model, 'levels': levels}),
                    env=client._profile_environment(), capture_output=True, encoding='utf-8',
                    timeout=45, creationflags=routes.HIDDEN)
                confirmed = verify.returncode == 0 and json.loads(verify.stdout).get('ok')
            except (OSError, ValueError, subprocess.TimeoutExpired):
                confirmed = False
            if not confirmed:
                return (f'{model} 原生对话已创建，档位尚未核对。请在中转专用窗口点击输入框下方的模型名，'
                        '选择「重试」刷新列表，无需重复启动。')
    label = f'{profile.label} · {model}'
    if revealed:
        return f'已在中转专用 Orca 窗口打开 {label} 原生对话。'
    return f'已创建 {label} 原生对话。请从任务栏切换到中转专用 Orca 窗口。'


def _claude_models(line, model):
    # Orca gets the Claude picker from the CLI's SDK initialization response.
    # All three aliases were explicitly pinned to this profile's single model.
    if b'"models"' not in line or b'"control_response"' not in line:
        return line
    try:
        packet = json.loads(line)
        if packet['type'] != 'control_response':
            return line
        reply = packet['response']['response']
        if ('commands' not in reply and packet['response'].get('request_id') != 'orca-model-discovery'
                or not isinstance(reply.get('models'), list)):
            return line
        supported = effort.levels('claude', model)
        for row in reply['models']:
            if row.get('value') not in {model, 'default', 'opus', 'sonnet', 'haiku'}:
                continue
            cli = row.get('supportedEffortLevels') or []
            levels = [v for v in supported if v in cli] if row.get('supportsEffort') else []
            row.update(supportsEffort=bool(levels), supportedEffortLevels=levels)
        return json.dumps(packet, ensure_ascii=False).encode() + b'\n'
    except (ValueError, KeyError, AttributeError, TypeError):
        return line


def _claude_stream(lines, model):
    """Bridge older Claude Code versions that expose models only in initialize."""
    pending = None
    discovered = None
    for line in lines:
        line = _claude_models(line, model)
        if b'"orca-model-discovery"' in line or b'"orca-signin-discovery"' in line:
            try:
                value = json.loads(line)
                response = value['response'] if value['type'] == 'control_response' else {}
                request_id = response.get('request_id')
                if (request_id == 'orca-model-discovery' and response.get('subtype') == 'error'
                        and response.get('error') == 'Unsupported control request subtype: list_models'):
                    pending, line = line, None
                elif request_id == 'orca-signin-discovery' and response.get('subtype') == 'success':
                    discovered = [row for row in response['response']['models']
                                  if row.get('value') == model and not row.get('disabled')]
            except (ValueError, KeyError, AttributeError, TypeError):
                pass
            if pending and discovered is not None:
                if discovered:
                    pending = json.dumps({'type': 'control_response', 'response': {
                        'request_id': 'orca-model-discovery', 'subtype': 'success',
                        'response': {'models': discovered}}}, ensure_ascii=False).encode() + b'\n'
                yield pending
                pending = None
        if line:
            yield line
    if pending:
        yield pending


def _run_route(path, args):
    value = state.read(path, {})
    profile = next((p for p in routes.profiles(include_roles=True) if p.key == value.get('profile') and p.ready and
                    p.digest == value.get('digest') and p.agent == value.get('agent')), None)
    if profile is None or path.parent.resolve() != _profile_dir(profile, value.get('model')).resolve():
        raise ValueError('中转配置已更新。请通过 SuperARIS 的媒体或单独对话重新打开。')
    model = value['model']
    env = dict(os.environ)
    key = routes._secret(profile)
    if profile.agent == 'codex':
        home = path.parent / 'codex-home'
        home.mkdir(exist_ok=True)
        env.update(CODEX_HOME=str(home), ORCA_CODEX_HOME=str(home), SUPERARIS_ROUTE_KEY=key)
        env.pop('OPENAI_API_KEY', None)
        env.pop('CODEX_API_KEY', None)
        provider = 'superaris_relay'
        settings = {'model_provider': provider, 'model': model, 'shell_environment_policy.exclude': ['SUPERARIS_ROUTE_KEY'],
                    f'model_providers.{provider}.name': 'SuperARIS Relay', f'model_providers.{provider}.base_url': profile.endpoint,
                    f'model_providers.{provider}.env_key': 'SUPERARIS_ROUTE_KEY',
                    f'model_providers.{provider}.wire_api': 'responses', f'model_providers.{provider}.requires_openai_auth': False}
        catalog = effort.codex_catalog(model, profile.effort, profile.context_window)
        if catalog:
            catalog_path = home / 'superaris-models.json'
            if state.read(catalog_path, {}) != catalog:
                state.write(catalog_path, catalog)
            settings['model_catalog_json'] = str(catalog_path)
            settings['model_reasoning_effort'] = catalog['models'][0]['default_reasoning_level']
        if profile.context_window:
            settings['model_context_window'] = profile.context_window
        if profile.endpoint == routes.RELAY:
            settings.update({f'model_providers.{provider}.http_headers.{header}': value for header, value in routes.RELAY_HEADER.items()})
        prefix = [arg for name, val in settings.items() for arg in ('-c', f'{name}={json.dumps(val, ensure_ascii=False)}')]
    else:
        home = path.parent / 'claude-home'
        home.mkdir(exist_ok=True)
        for name in ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_USE_BEDROCK',
                     'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'):
            env.pop(name, None)
        env['CLAUDE_CONFIG_DIR'] = str(home)
        env[profile.auth_field] = key
        endpoint = routes.RELAY_ORIGIN if profile.endpoint == routes.RELAY else profile.endpoint
        overrides = {'apiKeyHelper': '', 'env': {'ANTHROPIC_BASE_URL': endpoint, 'ANTHROPIC_MODEL': model,
                     'ANTHROPIC_SMALL_FAST_MODEL': model, 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',
                     **{f'ANTHROPIC_DEFAULT_{slot}_MODEL': model for slot in ('SONNET', 'OPUS', 'HAIKU')}}}
        env.update(overrides['env'])
        prefix = ['--settings', json.dumps(overrides, ensure_ascii=False)]
    if '--version' in args or '--help' in args:
        prefix = []
    else:
        state.write(path.parent / 'superaris-agent-start.json', {'agent': profile.agent, 'model': model, 'at': time.time()})
    # Windows Store executable paths include a version and can expire on update.
    executable = _command_for(profile.agent)
    adapt = profile.agent == 'claude' and 'stream-json' in args and bool(effort.levels('claude', model))
    process = subprocess.Popen([executable, *prefix, *args], env=env, stdout=subprocess.PIPE if adapt else None)
    try:
        if adapt:
            for line in _claude_stream(process.stdout, model):
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
        return process.wait()
    except (KeyboardInterrupt, BrokenPipeError):
        process.terminate()
        return process.wait()


if __name__ == '__main__':
    try:
        sys.exit(_run_route(Path(sys.argv[1]).resolve(), sys.argv[2:]))
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
