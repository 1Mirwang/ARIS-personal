"""Private JSON-over-stdio bridge from the local Orca panel to the launcher."""

import json
from pathlib import Path
import subprocess
import sys

from superaris import runtime, state
from superaris.orca import Orca
import routes
import effort
import native_chat
import role_switch
import role_restart
import team_recovery
import claude_route
import standalone
import media
import media_cache
import media_session


PREFERENCES = routes.DATA / 'preferences.json'


def project_path(text: str) -> Path:
    path = Path(text.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError('请输入完整的本机文件夹路径，例如 D:\\Research\\课题一。')
    return path.resolve()


def describe_project(project: Path) -> dict:
    bound = runtime.binding(project)
    roles = {role: {'provider': record.get('provider') or f'{record["harness"]} · 客户端默认',
                    'profileId': (record.get('credential') or {}).get('profile', ''),
                    'model': record.get('requested_model') or '客户端默认',
                    'endpoint': record.get('provider_endpoint', ''),
                    'agent': record['harness'],
                    'surface': 'chat' if record.get('chat_session_id') else 'terminal',
                    'sessionId': record.get('chat_session_id', ''),
                    'chatAgent': record.get('chat_agent', ''),
                    'chatEffort': record.get('chat_effort', ''),
                    'canApplyRoute': role_switch.selectable(bound, role),
                    'canRestartChat': role_restart.selectable(bound, role),
                    'verified': bool(record.get('provider_route_confirmed')),
                    'delivery': record.get('delivery', {}).get('phase', '')}
             for role, record in bound.get('roles', {}).items()}
    switchable = (bound.get('host') == 'orca' and bool(bound.get('worktree_selector')) and not bound.get('pending_start')
                  and set(roles) == set(routes.ROLES)
                  and all(record.get('launch_phase') == 'launched' and not record.get('chat_session_id')
                          for record in bound['roles'].values()))
    return {'path': str(project), 'exists': project.is_dir(), 'bound': bool(bound), 'roles': roles,
            'canSwitchToChat': bool(switchable), 'canRecoverTeam': team_recovery.available(project, bound),
            'receiver': team_recovery.receiver_state(project, bound)}


def team_result(project, message):
    try:
        team_recovery.remember_native(project)
    except (OSError, ValueError):
        message += ' 原生团队绑定备份暂未更新。'
    return {'message': message, 'project': describe_project(project)}


def preferences() -> dict:
    try:
        return state.read(PREFERENCES, {})
    except (ValueError, OSError):
        return {}


def catalog() -> dict:
    profiles = routes.profiles(include_roles=True)
    prefs = preferences()
    default = profiles[0]
    choices = prefs.get('roles', {})
    roles = {}
    for role in routes.ROLES:
        available = [p for p in profiles if not p.role or p.role == role]
        keys = {key: p for p in available for key in {p.key, f'{p.agent}/{p.id}'}}
        saved = choices.get(role)
        fallback = next((profile for profile in available if profile.role == role), default)
        initial_model = routes.MAIN_DEFAULT_MODEL if role == 'main' and fallback.id == routes.OFFICIAL else fallback.models[0]
        profile, model = (keys[saved[0]], saved[1]) if isinstance(saved, (list, tuple)) and len(saved) == 2 and saved[0] in keys else (
            fallback, initial_model)
        roles[role] = {'profile': profile.key, 'model': routes.resolve_model(profile.agent, profile.endpoint, model)}
    cards = [{'id': p.key, 'label': p.label, 'agent': p.agent, 'endpoint': p.endpoint,
              'models': p.models, 'ready': p.ready, 'source': p.source, 'role': p.role,
              'auth': p.auth_field, 'effort': p.effort, 'contextWindow': p.context_window, 'preset': p.preset,
              'nativeEngineer': claude_route.applies('engineer', p),
              'mainDefault': routes.MAIN_DEFAULT_MODEL if p.id == routes.OFFICIAL else ''} for p in profiles]
    project = prefs.get('project') or str(routes.DEFAULT_PROJECT)
    return {'profiles': cards, 'roles': roles, 'standalone': standalone.catalog(profiles), 'media': media.catalog(profiles),
            'effortModels': effort.catalog(),
            'surface': prefs.get('surface', 'chat'), 'chatPermissions': native_chat.permissions(),
            'project': describe_project(project_path(project))}


def role_choice(role, row, available):
    if role not in routes.ROLES:
        raise ValueError('角色无效。')
    if not isinstance(row, dict) or row.get('profile') not in available:
        raise ValueError(f'{routes.ROLES[role]}缺少供应商。')
    profile = available[row['profile']]
    if profile.role and profile.role != role:
        raise ValueError(f'{routes.ROLES[role]}不能使用另一角色的专用配置。')
    model = routes.resolve_model(profile.agent, profile.endpoint, str(row.get('model', '')).strip())
    try:
        routes.validate(profile, model)
    except ValueError as exc:
        raise ValueError(f'{routes.ROLES[role]} · {exc}') from exc
    return profile, model


def choices(value: dict) -> dict:
    if not isinstance(value, dict) or set(value) != set(routes.ROLES):
        raise ValueError('请为三个角色填写供应商和模型。')
    available = {profile.key: profile for profile in routes.profiles(include_roles=True)}
    return {role: role_choice(role, value[role], available) for role in routes.ROLES}


def dispatch(action: str, payload: dict) -> dict:
    if action == 'catalog':
        return catalog()
    if action == 'codex-models':
        return {'models': routes.codex_models(Orca(routes.OUTPUTS), timeout=12)}
    if action == 'media-projects':
        return media.projects(payload.get('preferred'), payload.get('current'))
    if action == 'media-target':
        project = media._project(payload.get('project'))
        return {'path': str(project), 'folder': str(media_cache.cache_dir(project))}
    if action == 'media-launch':
        return {'message': media_session.launch(project_path(str(payload.get('project', ''))), payload,
                                                 lambda line: emit({'progress': line}))}
    if action == 'standalone-test':
        return {'message': standalone.test(payload)}
    if action == 'standalone-launch':
        message = standalone.launch(project_path(str(payload.get('directory', ''))), payload,
                                    lambda line: emit({'progress': line}))
        return {'message': message}
    if action == 'save-chat-permission':
        updated = native_chat.save_permission(str(payload.get('role', '')), str(payload.get('mode', '')))
        return {'message': '已保存角色工具权限。', 'chatPermissions': updated}
    if action == 'save-api':
        profile = routes.save_shared(*(str(payload.get(field, '')) for field in ('preset', 'model', 'key', 'auth')),
                                     effort=str(payload.get('effort', '')))
        return {'message': 'API 配置已保存。', 'profile': profile, **catalog()}
    if action == 'save-role-api':
        role = payload.get('role')
        if role not in routes.ROLES:
            raise ValueError('角色无效。')
        base = next((profile for profile in routes.profiles(include_roles=True)
                     if profile.key == payload.get('base') and (not profile.role or profile.role == role)), None)
        if not base or not base.preset:
            raise ValueError('请先选用 AI Ping 或新中转的角色配置。')
        profile = routes.save_api(routes.ROLES[role] + '专用 API',
                                  *(str(payload.get(field, '')) for field in ('agent', 'endpoint', 'model', 'key', 'auth')),
                                  role=role, base=base, effort=str(payload.get('effort', '')),
                                  context_window=str(payload.get('contextWindow', '') or ''), preset_id=base.preset)
        prefs = preferences()
        model = routes.resolve_model(base.agent, str(payload.get('endpoint', '')).strip().rstrip('/'), payload['model'].strip())
        state.write(PREFERENCES, {**prefs, 'roles': {**prefs.get('roles', {}), role: (profile, model)}})
        return {'message': f'{routes.ROLES[role]}的专用配置已保存。新团队启动时生效。', 'profile': profile, **catalog()}
    if action == 'choose-folder':
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        try:
            folder = filedialog.askdirectory(parent=root, initialdir=routes.OUTPUTS,
                                             title='选择媒体项目文件夹' if payload.get('media') else
                                             '选择工作文件夹' if payload.get('standalone') else '选择研究项目文件夹',
                                             mustexist=True)
        finally:
            root.destroy()
        if payload.get('media'):
            return {'directory': str(Path(folder).resolve()) if folder else None}
        if payload.get('standalone'):
            return {'directory': str(Path(folder).resolve()) if folder else None,
                    'project': describe_project(Path(folder).resolve()) if folder else None}
        return {'project': describe_project(Path(folder).resolve()) if folder else None}
    if action == 'probe':
        profile = next((p for p in routes.profiles(include_roles=True) if p.key == payload.get('profile')
                        and (not p.role or p.role == payload.get('role'))), None)
        if not profile:
            raise ValueError('请先选择供应商。')
        return {'message': routes.probe(profile, str(payload.get('model', '')).strip())}
    if action == 'inspect':
        return {'project': describe_project(project_path(payload.get('project', '')))}
    if action == 'relay-models':
        return {'models': routes.relay_models(*(str(payload.get(field, '')) for field in ('preset', 'key', 'auth')))}
    if action == 'show-api-key':
        role = payload.get('role')
        profile = next((p for p in routes.profiles(include_roles=True) if p.key == payload.get('profile')
                        and (not p.role or p.role == role)), None)
        if not profile or not profile.ready or profile.source == 'official':
            raise ValueError('请选择已保存 Key 的 API 配置。')
        active = None
        if role in routes.ROLES and payload.get('project'):
            active = runtime.binding(project_path(payload['project'])).get('roles', {}).get(role)
        from key_dialog import show
        show(profile, active)
        return {'message': '已关闭本机 Key 查看窗口。'}
    if action == 'role-prompt':
        binding = runtime.binding(project_path(payload.get('project', '')))
        record = binding.get('roles', {}).get(payload.get('role'), {})
        if record.get('provider') and not record.get('provider_route_confirmed'):
            raise ValueError('该角色的供应商绑定尚未确认。')
        prompt = record.get('context', {}).get('prompt')
        if not prompt:
            raise ValueError('该角色暂无工作包。')
        return {'prompt': prompt}
    if action == 'apply-role-route':
        project = project_path(payload.get('project', ''))
        role = payload.get('role')
        available = {profile.key: profile for profile in routes.profiles(include_roles=True)}
        profile, model = role_choice(role, payload.get('choice'), available)
        message = role_switch.apply(project, role, profile, model, lambda line: emit({'progress': line}))
        return team_result(project, message)
    if action == 'refresh-efforts':
        project = project_path(payload.get('project', ''))
        return {'message': role_restart.refresh_efforts(project, payload.get('role'), payload.get('sessionId'))}
    if action == 'restart-role':
        project = project_path(payload.get('project', ''))
        message = role_restart.restart(project, payload.get('role'), lambda line: emit({'progress': line}),
                                       expected_session=payload.get('sessionId'))
        return team_result(project, message)
    if action in {'recover-team', 'resume-receiver'}:
        project = project_path(payload.get('project', ''))
        message = team_recovery.recover(project, lambda line: emit({'progress': line}),
                                        enable_receiver=action == 'resume-receiver')
        return {'message': message, 'project': describe_project(project)}
    if action in {'start', 'resume', 'switch-chat'}:
        project = project_path(payload.get('project', ''))
        if action == 'resume':
            return team_result(project, routes.resume(project))
        picked = choices(payload.get('roles'))
        if action == 'switch-chat':
            import chat_switch
            message = chat_switch.switch(project, picked, lambda line: emit({'progress': line}))
            return team_result(project, message)
        surface = str(payload.get('surface') or preferences().get('surface') or 'chat')
        if surface not in {'chat', 'terminal'}:
            raise ValueError('请选择 Orca 聊天或终端界面。')
        state.write(PREFERENCES, {'project': str(project), 'surface': surface,
                                  'roles': {role: (p.key, model) for role, (p, model) in picked.items()}})
        message = routes.start(project, picked, lambda line: emit({'progress': line}), surface=surface)
        return team_result(project, message)
    if action == 'open-panel':
        client = Orca(routes.OUTPUTS)
        client.call('plugin', 'open', 'local.superaris-panel')
        return {'message': '已打开 SuperARIS。'}
    raise ValueError('不支持此面板操作。')


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    try:
        request = json.load(sys.stdin)
        emit({'result': dispatch(request.get('action'), request.get('payload') or {})})
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        emit({'error': str(error)})
    except Exception:
        emit({'error': '本地操作失败。请重试或检查 SuperARIS 安装。'})
