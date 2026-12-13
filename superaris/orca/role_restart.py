"""Replace one native Orca team chat while preserving its workbench role."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import time

from superaris import receiver, runtime, state
from superaris.bridge import quiet_listener, role_attempt
from superaris.orca import Orca, OrcaError
from superaris.platform import FileLock, LockBusy

import chat_switch
import native_chat
import routes
import effort


def selectable(bound, role):
    record = bound.get('roles', {}).get(role, {})
    session = record.get('chat_session_id')
    return (role in routes.ROLES and bound.get('host') == 'orca' and bool(bound.get('worktree_selector'))
            and not bound.get('pending_start') and record.get('launch_phase') == 'launched'
            and bool(record.get('chat_agent') and session and record.get('pane_id') == 'orca_session_id:' + session))


def saved_route(old, role):
    profile_key = (old.get('credential') or {}).get('profile')
    profile = next((p for p in routes.profiles(include_roles=True)
                    if p.agent == old.get('harness') and p.endpoint == old.get('provider_endpoint')
                    and (not p.role or p.role == role)
                    and (p.key == profile_key if profile_key else p.source == 'official')), None)
    if not profile or not old.get('requested_model'):
        raise ValueError('原会话的供应商或地址已变更。请先核对该角色的 API 设置。')
    model = routes.resolve_model(profile.agent, profile.endpoint, old['requested_model'])
    routes.validate(profile, model)
    return profile, model


def placement(client, record):
    try:
        result = client.call('agent', 'show', record['pane_id'])['result']
    except OrcaError as error:
        if error.response.get('error', {}).get('code') == 'agent_unknown':
            return 'missing'
        raise
    if result.get('orcaSessionId') != record['chat_session_id'] or result.get('kind') != 'chat':
        raise ValueError('Orca 返回了另一条会话，请先核对角色。')
    if result.get('places') == []:
        return 'hidden'
    return client.verify_owner(record, client.project)['status']


def archived_chat_state(client, record):
    session_id = record['chat_session_id']
    if (record['pane_id'] != 'orca_session_id:' + session_id
            or Path(record.get('workspace_path') or '').resolve() != client.project):
        return None
    saved = client.call('agent', 'read', record['pane_id'], '--limit', '2').get('result', {})
    if (saved.get('orcaSessionId') == session_id and saved.get('kind') == 'chat'
            and saved.get('agent') == record.get('chat_agent')):
        return saved.get('state')
    return None


def window_action(client, record, runtime_id, action):
    node = shutil.which('node.exe')
    if not node:
        if action == 'levels':
            raise ValueError('无法读取原生会话的推理档位，请检查 Node.js。')
        return False
    cli = Path(client.binary).resolve().parents[1] / 'app.asar.unpacked' / 'out' / 'cli'
    result = subprocess.run([node, str(routes.PANEL / 'role_chat_window.cjs')], cwd=client.project,
                            input=json.dumps({'cli': str(cli), 'runtimeId': runtime_id,
                                              'sessionId': record['chat_session_id'], 'action': action}),
                            capture_output=True, encoding='utf-8', timeout=30, creationflags=routes.HIDDEN)
    if action == 'levels':
        if result.returncode:
            raise ValueError('Orca 未能读取原会话的模型选项，请检查该标签页。')
        return json.loads(result.stdout)
    return result.returncode == 0


def refresh_efforts(project, role, expected_session):
    """Reconnect only the selected, idle Pi tab if its own catalog is stale."""
    try:
        with FileLock(state.directory(project) / 'chat-switch.lock', blocking=False):
            bound = runtime.binding(project)
            record = bound.get('roles', {}).get(role, {})
            if (not selectable(bound, role) or not expected_session or record.get('chat_agent') != 'pi'
                    or record['chat_session_id'] != expected_session
                    or Path(record.get('workspace_path', '')).resolve() != project):
                raise ValueError('原会话已变化，请先检查项目目录。')
            wanted = record.get('chat_model', '')
            if not wanted.startswith('superaris-') or '/' not in wanted:
                raise ValueError('此会话的档位由原生客户端管理。')
            target = list(effort.levels(record['harness'], wanted.split('/', 1)[1]))
            if not target:
                raise ValueError('没有查到该模型的可调档位，原会话已保留。')
            c = Orca(project, bound=bound)
            live = c.verify_owner(record, project)
            rid = live['runtime_id']
            native_chat.refresh_existing()
            def menu():
                row = window_action(c, record, rid, 'levels')
                if row.get('model') != wanted:
                    raise ValueError('对话内已选用其他模型，原会话已保留。')
                return row.get('levels')
            def confirmed():
                return f'{routes.ROLES[role]}原对话已确认推理档位 · {" / ".join(target)}'
            if menu() == target:
                return confirmed()
            if live['status'] != 'done':
                raise ValueError('仅在本轮结束后重连，请先完成当前操作并保存草稿。')
            with quiet_listener(project), state.launch_lock(project):
                if runtime.binding(project).get('roles', {}).get(role) != record:
                    raise ValueError('角色绑定已变更，请刷新后重试。')
                delivery_ready(project, role, record)
                places = c.call('agent', 'show', record['pane_id'])['result']['places']
                if (len(places) != 1 or places[0].get('state') != 'done'
                        or 'id:' + places[0].get('worktreeId', '') != bound['worktree_selector']
                        or places[0].get('paneKey') != live['pane_key']):
                    raise ValueError('会话未空闲或位置发生变化，已跳过重连。')
                try:
                    if not window_action(c, record, rid, 'stop'):
                        raise ValueError('Orca 未确认原会话已断开。')
                finally:
                    if not window_action(c, record, rid, 'focus'):
                        raise ValueError('请在「项目工具」点「恢复已有会话绑定」找回原标签。')
            for _ in range(8):
                time.sleep(0.6)
                if menu() == target:
                    return confirmed()
            raise ValueError('原会话已重开，Orca 尚未确认新档位。请打开模型菜单再点刷新。')
    except LockBusy as exc:
        raise ValueError('会话正在交接，稍后再试。') from exc


def delivery_ready(project, role, record):
    if (record.get('delivery', {}).get('phase') in {'attempting', 'unknown'}
            or role_attempt(project, role) or role_attempt(project, role, 'settles')):
        raise ValueError('这个角色有一条待核实的投递回执。请先在原对话或工作包中核对，避免重复执行。')


def restart(project, role, progress, *, expected_session=None):
    root = state.directory(project)
    if not selectable(runtime.binding(project), role):
        raise ValueError('仅可重启已有团队绑定的 Orca 原生会话。')
    try:
        lock = FileLock(root / 'chat-switch.lock', blocking=False).acquire()
    except LockBusy as exc:
        raise ValueError('这个项目已有一项会话切换正在进行。') from exc
    try:
        return _restart(project, root, role, progress, expected_session)
    finally:
        lock.release()


def _restart(project, root, role, progress, expected_session):
    bound = runtime.binding(project)
    if not selectable(bound, role):
        raise ValueError('原会话已变化，请重新检查项目。')
    old = bound['roles'][role]
    if expected_session and old['chat_session_id'] != expected_session:
        raise ValueError('该角色已切换会话。请检查当前项目，再确认要重启的会话。')
    client = Orca(project, bound=bound)
    runtime_id = client.ensure_ready()['runtime']['runtimeId']
    if not client._workspace():
        raise ValueError('找不到已绑定的原 Orca 工作区。')
    label = routes.ROLES[role]
    delivery_ready(project, role, old)
    identity = sha256(old['pane_id'].encode()).hexdigest()[:20]
    checkpoint = root / 'role-routes' / f'restart-{role}-{identity}.json'

    progress(f'正在检查{label}的原会话…')
    placement(client, old)

    profile, model = saved_route(old, role)
    choices = {role: (profile, model)}
    routes.check_official_account(client, choices)
    target = native_chat.prepare(client, choices, keep_pi=old['chat_agent'] == 'pi')[role]
    if target[0] != old['chat_agent']:
        raise ValueError('当前配置会切换原生客户端。请通过角色线路设置应用这项变更。')
    previous = old.get('chat_effort')
    if previous and (profile.source == 'official' or (
            not profile.effort and previous in effort.levels(profile.agent, model))):
        target = (target[0], target[1], previous)
    stage = state.read(checkpoint, {'target': list(target), 'roles': {}, 'previous': old})
    if stage.get('target') != list(target):
        raise ValueError('这个角色上次的重启仍待确认。请检查之前打开的标签页和所用的线路。')
    progress(f'正在验证{label}的新会话 · {model}…')
    new = chat_switch.prepare_chat(client, project, role, old, profile, model, target, stage, checkpoint, focus=True)
    if not new.get('chat_session_id') or new['chat_session_id'] == old['chat_session_id']:
        raise ValueError('Orca 尚未返回独立的新会话，角色绑定未切换。')

    receiving = receiver.status(project)
    paused = receiving['enabled'] and receiving['managed_process_alive']
    if paused:
        receiver.stop(project)
    committed = False
    receiver_note = ''
    try:
        with quiet_listener(project), state.launch_lock(project):
            latest = runtime.binding(project)
            recorded = latest.get('roles', {}).get(role, {})
            if recorded.get('pane_id') != old['pane_id'] or latest.get('worktree_selector') != bound['worktree_selector']:
                raise ValueError('原角色会话在重启期间发生变化。请重新检查团队。')
            delivery_ready(project, role, recorded)
            live = client.verify_owner(new, project)
            if live['runtime_id'] != runtime_id or live['status'] not in ('idle', 'done'):
                raise ValueError('新会话尚未就绪，请重试以检查同一个标签页。')
            previous = placement(client, recorded)
            if previous not in {'idle', 'done', 'missing', 'hidden'}:
                progress(f'正在停止{label}原会话的当前操作…')
                if (not window_action(client, recorded, runtime_id, 'stop')
                        or placement(client, recorded) not in {'missing', 'hidden', 'idle', 'done'}):
                    raise ValueError('Orca 尚未确认旧会话已停止。请在该标签页点停止，再重试重启。')
            for field in ('context', 'inputs', 'pending_context'):
                if field in recorded:
                    live[field] = recorded[field]
            latest['roles'][role] = live
            runtime.save_binding(project, latest)
            committed = True
    finally:
        if paused or (committed and receiving['enabled']):
            try:
                if paused:
                    deadline = time.monotonic() + 8
                    while receiver.status(project)['managed_process_alive'] and time.monotonic() < deadline:
                        time.sleep(0.1)
                receiver.ensure_receiver(project, enable=paused)
            except (OSError, RuntimeError, ValueError):
                receiver_note = '团队接收器尚未就绪，可在项目中核对收件状态。'
                if paused:
                    control = root / 'receiver-control.json'
                    state.write(control, {**state.read(control, {}), 'enabled': True})
    try:
        client.call('chat', 'rename', '--session', new['chat_session_id'],
                    '--name', f'SuperARIS · {label} · {project.name}')
    except OrcaError:
        pass
    try:
        focused = window_action(client, new, runtime_id, 'focus')
    except (OSError, subprocess.SubprocessError):
        focused = False
    location = '可从项目工作包继续。' if focused else f'请在 {project.name} 工作区查看新的{label}标签。'
    return f'{project.name} · {label}已切换到验证通过的新会话。{location}{receiver_note}'
