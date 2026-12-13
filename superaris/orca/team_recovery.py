"""Verify and reconnect the existing native Orca chats of a research team."""

from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
import time

from superaris import receiver, runtime, state
from superaris.bridge import quiet_listener
from superaris.orca import Orca, OrcaError
from superaris.platform import FileLock, LockBusy

import chat_switch
import role_restart
import routes


NATIVE_BACKUP = 'launch.last-native-team.json'
IDENTITY_FIELDS = ('project', 'session', 'host', 'worktree_selector', 'execution_environment')


def complete_team(value):
    records = value.get('roles', {})
    return (value.get('host') == 'orca' and bool(value.get('worktree_selector')) and not value.get('pending_start')
            and set(records) == set(routes.ROLES)
            and all(row.get('launch_phase') == 'launched' for row in records.values()))


def native_team(value):
    if not complete_team(value):
        return False
    records = value['roles'].values()
    sessions = {record.get('chat_session_id') for record in records}
    return len(sessions) == len(routes.ROLES) and all(
        record.get('chat_session_id') and record.get('provider_route_confirmed') and record.get('chat_agent')
        and record.get('pane_id') == 'orca_session_id:' + record['chat_session_id'] for record in records
    )


def available(project, bound):
    if not complete_team(bound):
        return False
    if native_team(bound):
        return True
    root = state.directory(project)
    return not any(row.get('chat_session_id') for row in bound['roles'].values()) and (
        (root / NATIVE_BACKUP).is_file()
        or ((root / 'launch.before-antigravity-subscription.json').is_file()
            and (root / 'antigravity-subscription-handoff.json').is_file()
            and (root / 'chat-switch.json').is_file())
    )


def remember_native(project):
    """Save the exact role identities after a successful panel operation."""
    with state.launch_lock(project):
        bound = runtime.binding(project)
        if native_team(bound):
            path = state.directory(project) / NATIVE_BACKUP
            if state.read(path, {}) != bound:
                state.write(path, bound)


def recorded_team(root, bound):
    if native_team(bound):
        return bound
    saved = state.read(root / NATIVE_BACKUP)
    if saved is None:
        # Earlier plugin builds did not keep a general native-team snapshot.
        # Verify the saved chats against the original conversion receipts and
        # verify the currently-bound terminals against that later handoff.
        saved = state.read(root / 'launch.before-antigravity-subscription.json', {})
        handoff = state.read(root / 'antigravity-subscription-handoff.json', {})
        switch = state.read(root / 'chat-switch.json', {})
        if (handoff.get('worktree_selector') != bound['worktree_selector']
                or not native_team(saved)):
            raise ValueError('这个项目没有可核实的原生会话绑定备份。')
        for role in routes.ROLES:
            record = saved['roles'][role]
            receipt = switch.get('roles', {}).get(role, {})
            if (bound['roles'][role].get('pane_id') != handoff.get('roles', {}).get(role, {}).get('pane_id')
                    or record['chat_session_id'] != receipt.get('session')
                    or not receipt.get('receipt') or record.get('delivery', {}).get('receipt') != receipt['receipt']
                    or [record['chat_agent'], record.get('chat_model')] != switch.get('targets', {}).get(role, [])[1:3]):
                raise ValueError('旧切换回执与当前绑定不一致。请核对原会话和项目后再恢复。')
    if not native_team(saved) or any(saved.get(field) != bound.get(field) for field in IDENTITY_FIELDS):
        raise ValueError('原生会话备份与所选团队的工作区不一致。')
    return saved


def verify_team(client, project, bound, saved, runtime_id):
    workspace = client._workspace()
    if not workspace or 'id:' + workspace['worktreeId'] != bound['worktree_selector']:
        raise ValueError('Orca 未确认这个团队原来的本机工作区。')
    if saved is not bound:
        terminals = {row.get('handle') for row in client._terminals()}
        for role, row in bound['roles'].items():
            if row.get('pane_id') in terminals and not chat_switch.operator_closed(client, project, row):
                raise ValueError(f'{routes.ROLES[role]}的原终端仍在 Orca 中，无法确认可以交接。')
    records = {}
    for role, row in saved['roles'].items():
        packet_path = row.get('context', {}).get('packet')
        packet = Path(packet_path).resolve() if packet_path else None
        if packet is None or not packet.is_relative_to(state.directory(project).resolve()) or not packet.is_file():
            raise ValueError(f'找不到{routes.ROLES[role]}的原工作包，请检查项目后再恢复。')
        try:
            live = client.verify_owner(row, project)
        except OrcaError:
            if (role_restart.placement(client, row) != 'hidden'
                    or role_restart.archived_chat_state(client, row) is None):
                raise
            if not role_restart.window_action(client, row, runtime_id, 'focus'):
                raise ValueError(f'Orca 无法重新打开{routes.ROLES[role]}的原会话，请在会话历史中核对。') from None
            live = client.verify_owner(row, project)
        if live['runtime_id'] != runtime_id or not live.get('pane_key'):
            raise ValueError('Orca 会话身份已变化，请刷新项目后重试。')
        records[role] = live
    return records


def check_delivery(root, bound):
    bridge = state.read(root / 'bridge.json', {})
    if (bridge.get('attempts') or bridge.get('settles')
            or any(row.get('delivery', {}).get('phase') in {'attempting', 'unknown'} for row in bound['roles'].values())):
        raise ValueError('还有待核实的投递。请在原主控对话中对照工作包与角色回执并处理，再重试。')


def receiver_state(project, bound):
    if not complete_team(bound):
        return None
    current = receiver.status(project)
    if not current['enabled']:
        return 'disabled'
    return 'running' if (current['managed_process_alive'] and current.get('status') == 'running'
                         and receiver.same_owner(current.get('owner', {}), receiver.signature(bound))) else 'stopped'


def recover(project, progress, *, enable_receiver=False):
    root = state.directory(project)
    initial = runtime.binding(project)
    if enable_receiver:
        if not complete_team(initial):
            raise ValueError('请先打开已绑定的 Orca 团队，再恢复接收器。')
    elif not available(project, initial):
        raise ValueError('这个项目没有可以核实的 Orca 原生团队或绑定备份。')
    try:
        with FileLock(root / 'chat-switch.lock', blocking=False):
            bound = runtime.binding(project)
            if enable_receiver and not native_team(bound):
                if not complete_team(bound) or Path(bound.get('project', '')).resolve() != project:
                    raise ValueError('请先打开已绑定的 Orca 团队，再恢复接收器。')
                check_delivery(root, bound)
                start_receiver(project, progress, enable=True)
                return f'{project.name} 的团队接收器已运行。'
            return _recover(project, root, progress, bound, enable_receiver=enable_receiver)
    except LockBusy as exc:
        raise ValueError('这个项目已有一项会话切换正在进行。') from exc


def start_receiver(project, progress, *, enable):
    progress('正在启动团队接收器…')
    result = receiver.ensure_receiver(project, enable=enable)
    if not result['managed_process_alive'] or result.get('status') != 'running':
        raise ValueError('接收器未能启动。请确认原主控会话已打开，再点「恢复接收器」。')


def _recover(project, root, progress, bound, *, enable_receiver):
    if not available(project, bound) or Path(bound.get('project', '')).resolve() != project:
        raise ValueError('项目或团队绑定已变化，请重新检查目录。')
    saved = recorded_team(root, bound)
    check_delivery(root, bound)
    if saved is not bound:
        check_delivery(root, saved)
    client = Orca(project, bound=bound)
    runtime_id = client.ensure_ready()['runtime']['runtimeId']
    progress('正在核对原有的主控、工程和写作会话…')
    records = verify_team(client, project, bound, saved, runtime_id)
    verified = {**bound, 'roles': records}
    identity_changed = saved is not bound or any(
        records[role].get(field) != bound['roles'][role].get(field)
        for role in routes.ROLES for field in ('runtime_id', 'pane_key')
    )
    receiving = receiver.status(project)
    paused = receiving['enabled'] and receiving['managed_process_alive'] and (
        identity_changed or not receiver.same_owner(receiving.get('owner', {}), receiver.signature(verified))
    )
    if paused:
        receiver.stop(project)
    try:
        with (quiet_listener(project) if identity_changed else nullcontext()), state.launch_lock(project):
            if runtime.binding(project) != bound:
                raise ValueError('核对期间团队绑定发生变化，请刷新项目后重试。')
            check_delivery(root, bound)
            if identity_changed:
                records = verify_team(client, project, bound, saved, runtime_id)
                verified = {**bound, 'roles': records}
                timestamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
                state.write(root / f'launch.before-recovery-{timestamp}.json', bound)
                runtime.save_binding(project, verified)
            state.write(root / NATIVE_BACKUP, verified)
    finally:
        if paused:
            deadline = time.monotonic() + 8
            while receiver.status(project)['managed_process_alive'] and time.monotonic() < deadline:
                time.sleep(.1)
            control = root / 'receiver-control.json'
            state.write(control, {**state.read(control, {}), 'enabled': True})

    if not receiving['enabled'] and not enable_receiver:
        return f'{project.name} 的三个原生会话已核对。可点「启用接收器」恢复团队收件。'

    start_receiver(project, progress, enable=enable_receiver)
    return f'{project.name} 已连接三个原有 Orca 会话，团队接收器正在运行。'
