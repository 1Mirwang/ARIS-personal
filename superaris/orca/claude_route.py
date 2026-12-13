"""Give the engineer's native Claude session a local AI Ping credential helper."""

import os
from pathlib import Path
import subprocess
import sys

from superaris import state
from superaris.orca import OrcaError
from superaris.platform import FileLock

import routes
import effort


def native(client, role, profile, model):
    # Never trust the generic Claude aliases as proof a custom model has a picker.
    if not applies(role, profile):
        return False
    wanted = effort.levels('claude', model)
    if not wanted:
        return True
    try:
        result = client.call('agent', 'models', '--agent', 'claude',
                             '--worktree', 'path:' + str(client.project), timeout=20)['result']
    except OrcaError:
        return False
    return any(row.get('id') == model and {e.get('value') for e in row.get('efforts', [])} == set(wanted)
               for row in result.get('models', []))


def applies(role, profile):
    return (role == 'engineer' and profile.agent == 'claude' and profile.preset == 'aiping-claude'
            and profile.endpoint == routes.AIPING_ANTHROPIC and profile.auth_field == 'ANTHROPIC_AUTH_TOKEN')


def settings_path(project):
    path = project / '.claude' / 'settings.local.json'
    if not path.resolve().is_relative_to(project.resolve()):
        raise ValueError('Claude 本机设置指向了项目目录之外。')
    return path


def helper_command():
    return subprocess.list2cmdline([sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve()), 'credential'])


def identity(profile):
    return {'profile': profile.key, 'digest': profile.digest, 'endpoint': profile.endpoint}


def configure(project, profile, model):
    path = settings_path(project)
    root = state.directory(project)
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(root / 'claude-route.lock'):
        original = state.read(path, {})
        env = original.get('env', {})
        helper = helper_command()
        if (original.get('apiKeyHelper') not in {None, '', helper}
                or env.get('ANTHROPIC_BASE_URL') not in {None, '', routes.AIPING_ANTHROPIC}
                or any(env.get(key) for key in ('ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY', 'CLAUDE_CODE_USE_BEDROCK',
                                                'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'))):
            raise ValueError('此项目的 Claude 本机设置已有其他供应商或凭据，请先核对 .claude/settings.local.json。')
        # Keep permission settings in Orca. Only configure provider details here.
        updates = {'ANTHROPIC_BASE_URL': profile.endpoint,
                   'ANTHROPIC_MODEL': model, 'ANTHROPIC_SMALL_FAST_MODEL': model,
                   'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1', 'API_TIMEOUT_MS': '3000000',
                   **{f'ANTHROPIC_DEFAULT_{slot}_MODEL': model for slot in ('SONNET', 'OPUS', 'HAIKU')}}
        value = {**original, 'env': {**env, **updates}, 'apiKeyHelper': helper}
        assignment = root / 'claude-engineer.json'
        desired = identity(profile)
        if state.read(assignment) != desired:
            state.write(assignment, desired)
        if value != original:
            state.write(path, value)


def require_verified(project, profile):
    if state.read(state.directory(project) / 'claude-engineer-auth.json') != identity(profile):
        raise ValueError('Orca 的 Claude 对话尚未通过工程角色的 AI Ping 密钥验证。')


def credential(project):
    root = state.directory(project)
    assignment = state.read(root / 'claude-engineer.json', {})
    settings = state.read(settings_path(project), {})
    endpoint = settings.get('env', {}).get('ANTHROPIC_BASE_URL')
    if (endpoint != routes.AIPING_ANTHROPIC or settings.get('apiKeyHelper') != helper_command()
            or os.environ.get('ANTHROPIC_BASE_URL') not in {None, '', endpoint}):
        raise ValueError('Claude AI Ping settings do not match the current workspace.')
    profile = next((p for p in routes.profiles(include_roles=True)
                    if p.ready and applies('engineer', p) and identity(p) == assignment), None)
    if not profile:
        raise ValueError('The AI Ping profile changed. Reapply the engineer route.')
    secret = routes._secret(profile)
    state.write(root / 'claude-engineer-auth.json', assignment)
    return secret


if __name__ == '__main__':
    try:
        if sys.argv[1:] != ['credential']:
            raise ValueError('Expected a Claude credential request.')
        sys.stdout.write(credential(Path.cwd().resolve()))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
