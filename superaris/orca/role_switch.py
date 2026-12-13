"""Verify a replacement route and bind one existing Orca worker to it."""

from hashlib import sha256
import time

from superaris import receiver, runtime, state
from superaris.bridge import quiet_listener
from superaris.orca import Orca, OrcaError
from superaris.platform import FileLock, LockBusy

import chat_switch
import native_chat
import role_restart
import routes


WORKERS = {'engineer', 'writer'}
IDLE = {'idle', 'done'}


def selectable(bound, role):
    record = bound.get('roles', {}).get(role, {})
    return (role in WORKERS and bound.get('host') == 'orca' and bool(bound.get('worktree_selector'))
            and not bound.get('pending_start') and record.get('launch_phase') == 'launched'
            and bool(record.get('pane_id')))


def check_quiet(client, project, bound, role):
    if not selectable(bound, role):
        raise ValueError('请先确认项目已有已绑定的工程或写作会话。')
    if client.verify_owner(bound['roles']['main'], project)['status'] not in IDLE:
        raise ValueError('主控正在操作，请等这一步结束后再更换角色线路。')
    old = bound['roles'][role]
    root = state.directory(project)
    bridge = state.read(root / 'bridge.json', {})
    if bridge.get('attempts') or bridge.get('settles') or old.get('delivery', {}).get('phase') in {'attempting', 'unknown'}:
        raise ValueError('项目还有未核实的投递回执。请先核对回执。')
    if old.get('chat_session_id'):
        label = routes.ROLES[role]
        status = role_restart.placement(client, old)
        if status == 'hidden':
            if role_restart.archived_chat_state(client, old) not in IDLE:
                raise ValueError(f'无法确认{label}的旧会话已空闲。请从 Orca 会话历史核对后再切换。')
        elif status == 'missing':
            raise ValueError(f'Orca 找不到{label}的旧会话记录。请用「重启{label}」恢复该角色，再应用新线路。')
        elif status not in IDLE:
            raise ValueError(f'{label}还在处理消息，请等当前请求结束。')
    else:
        chat_switch.check_idle(client, project, {role: old}, require_no_active=False)

    for path in (root / 'handles').glob('*.json'):
        handle = state.read(path, {})
        if not handle.get('active') or role not in (handle.get('worker_role'), handle.get('owner_role')):
            continue
        reports = sorted((root / 'reports' / path.stem).glob('*.json'))
        if not reports or state.read(reports[-1], {}).get('outcome') not in {'blocked', 'failed'}:
            raise ValueError(f'任务 {path.stem} 尚在交付或等待验收。请先在主控确认结果。')
    return old


def apply(project, role, profile, model, progress, *, focus=True):
    root = state.directory(project)
    if not selectable(runtime.binding(project), role):
        raise ValueError('请先打开已有的 Orca 工程或写作会话。')
    try:
        lock = FileLock(root / 'chat-switch.lock', blocking=False).acquire()
    except LockBusy as exc:
        raise ValueError('该项目正在切换会话。') from exc
    try:
        return _apply(project, root, role, profile, model, progress, focus=focus)
    finally:
        lock.release()


def _apply(project, root, role, profile, model, progress, *, focus):
    bound = runtime.binding(project)
    client = Orca(project, bound=bound)
    old = check_quiet(client, project, bound, role)
    identity = sha256(f'{old["pane_id"]}:chat:{profile.key}:{profile.digest}:{model}'.encode()).hexdigest()[:20]
    checkpoint = root / 'role-routes' / f'{role}-{identity}.json'
    stage = state.read(checkpoint, {'roles': {}, 'previous': old})
    progress(f'正在验证{routes.ROLES[role]}的新线路 · {profile.label} / {model}')
    choices = {role: (profile, model)}
    routes.check_official_account(client, choices)
    target = native_chat.prepare(client, choices)[role]
    new = chat_switch.prepare_chat(client, project, role, old, profile, model, target, stage, checkpoint, focus=focus)

    receiving = receiver.status(project)
    stopped = receiving['enabled'] and receiving['managed_process_alive']
    if stopped:
        receiver.stop(project)
    try:
        with quiet_listener(project), state.launch_lock(project):
            latest = runtime.binding(project)
            if latest.get('roles', {}).get(role, {}).get('pane_id') != old['pane_id']:
                raise ValueError('此角色的原会话已变化，请检查目录后重试。')
            check_quiet(client, project, latest, role)
            live = client.verify_owner(new, project)
            if live['status'] not in IDLE:
                raise ValueError('新会话仍在处理请求，请等这一轮结束。')
            latest['roles'][role] = live
            runtime.save_binding(project, latest)
    finally:
        if stopped:
            deadline = time.monotonic() + 6
            while receiver.status(project)['managed_process_alive'] and time.monotonic() < deadline:
                time.sleep(.1)
            receiver.ensure_receiver(project, enable=True)
        elif receiving['enabled'] and runtime.binding(project).get('roles', {}).get(role, {}).get('pane_id') == new['pane_id']:
            receiver.ensure_receiver(project)

    title = f'SuperARIS · {routes.ROLES[role]} · {project.name}'
    try:
        client.call('chat', 'rename', '--session', new['chat_session_id'], '--name', title)
    except OrcaError:
        pass  # The binding has already been committed and does not depend on the title.
    return f'{routes.ROLES[role]}已应用 {profile.label} · {model}。可从新会话继续待办。'
