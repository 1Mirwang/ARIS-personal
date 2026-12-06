"""Launch a provider-bound Gemini role inside its SuperARIS workspace."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from superaris import state
from superaris.orca import OrcaError, gemini_lock_path
from superaris.platform import FileLock
import routes


GEMINI_HOME = routes.DATA / 'gemini-session'
GEMINI_JS = routes.DATA / 'gemini-cli' / 'node_modules' / '@google' / 'gemini-cli' / 'bundle' / 'gemini.js'


def install_orca_mail_policy(binary: str) -> Path:
    policy = GEMINI_HOME / '.gemini' / 'policies' / 'superaris-orca-mail.toml'
    cli = str(Path(binary).resolve())
    quoted = cli.replace("'", "''")
    programs = ('orca', 'orca.exe', cli, f"& '{quoted}'", f'& "{cli}"',
                f"'{quoted}'", f'"{cli}"')
    commands = ('check --terminal', 'check --help', 'reply --id', 'reply --help')
    prefixes = [f'{program} orchestration {command}' for program in programs for command in commands]
    content = (
        '# SuperARIS Gemini role mail.\n'
        '[[rule]]\n'
        'toolName = "run_shell_command"\n'
        f'commandPrefix = {json.dumps(prefixes, ensure_ascii=False)}\n'
        'decision = "allow"\n'
        'priority = 100\n'
        'modes = ["default", "autoEdit"]\n'
    )
    if not policy.is_file() or policy.read_text(encoding='utf-8') != content:
        policy.parent.mkdir(parents=True, exist_ok=True)
        updated = policy.with_name(f'{policy.name}.{os.getpid()}.tmp')
        updated.write_text(content, encoding='utf-8')
        updated.replace(policy)
    return policy


def node_path() -> str:
    node = shutil.which('node.exe') or shutil.which('node')
    if not node or not GEMINI_JS.is_file():
        raise ValueError('本地 Gemini CLI 组件不可用。')
    return node


def launch_role(client, project: Path, route: dict) -> dict:
    ticket = route['ticket']
    gemini_lock_path(project, ticket)
    install_orca_mail_policy(client.binary)
    selector = 'id:' + route['workspace']
    python, script = (str(path).replace("'", "''") for path in (sys.executable, __file__))
    reply = client.call('terminal', 'create', '--worktree', selector, '--shell', 'powershell.exe',
                        '--command', f"& '{python}' -X utf8 -B '{script}' '{ticket}'; exit $LASTEXITCODE",
                        '--title', f'SuperARIS · {routes.ROLES[route["role"]]} · Gemini', '--keep-open')
    terminal = reply.get('result', {}).get('terminal', {})
    if not terminal.get('handle') or terminal.get('worktreeId') != route['workspace']:
        raise OrcaError('Orca 未返回此 Gemini 角色的终端。', reply)
    reply['result']['outcome'] = {'kind': 'terminal', 'handle': terminal['handle']}
    acknowledgement = routes.DATA / 'launches' / (ticket + '.ack.json')
    deadline = time.monotonic() + 12
    while not acknowledgement.is_file():
        if time.monotonic() >= deadline:
            raise OrcaError('Gemini 角色未确认启动。请检查新建终端中的错误。', reply)
        time.sleep(0.2)
    return reply


def run(ticket: str) -> int:
    project = Path.cwd().resolve()
    lock = gemini_lock_path(project, ticket)
    stage = routes.DATA / 'launches'
    route = state.read(stage / (ticket + '.json'), {})
    if (route.get('ticket') != ticket or route.get('agent') != 'gemini'
            or route.get('expires', 0) <= time.time() or project != Path(route.get('project', '')).resolve()):
        raise ValueError('Gemini 角色的启动配置已失效。')
    role, model = route['role'], route['model']
    card = next((p for p in routes.profiles(include_roles=True) if p.id == route['card'] and p.agent == 'gemini'
                 and p.digest == route['digest'] and p.endpoint == route['endpoint']
                 and (not p.role or p.role == role)), None)
    if card is None:
        raise ValueError('Gemini API 配置已更新，请重新启动该团队。')
    routes.validate(card, model)
    node = node_path()
    settings = GEMINI_HOME / '.gemini' / 'settings.json'
    config = state.read(settings, {})
    security = config.get('security', {})
    auth = security.get('auth', {})
    if auth.get('selectedType') != 'gemini-api-key':
        state.write(settings, {**config, 'security': {**security, 'auth': {**auth, 'selectedType': 'gemini-api-key'}}})
    env = {**os.environ, 'GEMINI_CLI_HOME': str(GEMINI_HOME), 'GEMINI_TELEMETRY_ENABLED': 'false',
           'GOOGLE_GEMINI_BASE_URL': routes.gemini_base(card.endpoint), 'GOOGLE_GENAI_API_VERSION': 'v1beta',
           'GOOGLE_GENAI_USE_VERTEXAI': 'false', 'GEMINI_MODEL': model, 'GEMINI_API_KEY': routes._secret(card)}
    env.pop('GOOGLE_API_KEY', None)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(lock, blocking=False):
        args = [node, str(GEMINI_JS), '--model', model]
        with subprocess.Popen(args, env=env) as child:
            receipt = {field: route[field] for field in ('workspace', 'role', 'agent', 'provider', 'model')}
            try:
                state.write(stage / (ticket + '.ack.json'), receipt)
            except OSError:
                child.terminate()
                raise
            return child.wait()


if __name__ == '__main__':
    try:
        sys.exit(run(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(str(error))
