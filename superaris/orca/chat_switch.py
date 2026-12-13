"""Move an idle Orca terminal team to native chat in the same project."""

from pathlib import Path
import time

from superaris import receiver, runtime, state
from superaris.bridge import quiet_listener
from superaris.client import read_screen
from superaris.delivery import empty_agy_input, empty_codex_input
from superaris.orca import Orca, OrcaError
from superaris.platform import FileLock, LockBusy

import native_chat
import routes
import claude_route


READY = 'SUPERARIS_CHAT_READY'
TERMINAL_FIELDS = {'pane_id', 'pane_key', 'process_incarnation', 'pty_id', 'pid', 'native_session_id',
                   'gemini_ticket', 'delivery', 'launch_receipt', 'title_receipt', 'operation_id',
                   'launch_error', 'bootstrap_pending', 'pending_context', 'credential'}


def source_roles(bound):
    roles = bound.get('roles', {})
    if (bound.get('host') != 'orca' or not bound.get('worktree_selector') or bound.get('pending_start')
            or set(roles) != set(routes.ROLES)
            or any(record.get('chat_session_id') or record.get('launch_phase') != 'launched'
                   for record in roles.values())):
        raise ValueError('此操作适用于已启动的三角色 Orca 终端团队。')
    return roles


def operator_closed(client, project, record):
    terminal = client.terminal(record['pane_id'])
    return ((terminal.get('exitCause') or {}).get('kind') == 'operator_close'
            and terminal.get('connected') is False and terminal.get('writable') is False
            and terminal.get('handle') == record['pane_id']
            and terminal.get('incarnationId') == record['process_incarnation']
            and terminal.get('ptyId') == record['pty_id']
            and f'{terminal.get("tabId")}:{terminal.get("leafId")}' == record['pane_key']
            and terminal.get('executionHostId') == record['execution_host'] == 'local'
            and 'id:' + terminal.get('worktreeId', '') == client.bound['worktree_selector']
            and Path(terminal.get('worktreePath') or '').resolve() == project)


def check_idle(client, project, records, *, require_no_active=True):
    root = state.directory(project)
    bridge = state.read(root / 'bridge.json', {})
    if bridge.get('attempts') or bridge.get('settles'):
        raise ValueError('当前还有未核实的投递回执。请等原团队确认后再切换。')
    runtime_id = client.ensure_ready()['runtime']['runtimeId']
    blockers = []
    for role, record in records.items():
        label = routes.ROLES[role]
        if any(not record.get(field) for field in ('process_incarnation', 'pty_id', 'pane_key', 'execution_host')):
            raise ValueError(f'{label}缺少原终端的会话凭据。请先核对 Orca 中的终端。')
        if record.get('delivery', {}).get('phase') in {'attempting', 'unknown'}:
            blockers.append(f'{label}的投递回执待确认')
            continue
        inbox = client.call('orchestration', 'check', '--terminal', record['pane_id'], '--peek').get('result', {})
        if inbox.get('messages') != []:
            blockers.append(f'{label}有未读消息或收件箱状态待核对')
        # Orca can restart its runtime while the exact local PTY survives.
        # Only this cutover tolerates that change, and only with the original PTY proof.
        try:
            live = client.verify_owner({**record, 'runtime_id': None}, project)
        except OrcaError:
            if operator_closed(client, project, record):
                continue
            raise
        if (live['runtime_id'] != runtime_id or live['pty_id'] != record['pty_id']):
            raise ValueError(f'{label}的 Orca 运行实例或原终端已变化。请检查这三个终端后再切换。')
        harness = live['harness']
        if live['status'] not in {'idle', 'done'} and harness != 'gemini':
            blockers.append(f'{label}的 Orca 状态为 {live["status"]}')
            continue
        screen = read_screen(client, live['pane_id'])
        if harness == 'gemini':
            footer = screen.splitlines()[-12:]
            idle = (any(line.lstrip().lstrip('>* ').strip() == 'Type your message or @path/to/file' for line in footer)
                    and not any('esc to cancel' in line or 'Thinking...' in line for line in footer))
        else:
            parse = {'codex': empty_codex_input, 'agy': empty_agy_input}.get(harness)
            idle = parse is not None and parse(screen)
        if not idle:
            blockers.append(f'无法确认{label}的输入框为空')
    if blockers:
        raise ValueError('。'.join(blockers) + '。请确认后再切换。')
    if require_no_active and any(state.read(path, {}).get('active') for path in (root / 'handles').glob('*.json')):
        raise ValueError('项目还有未收尾的 SuperARIS 任务。请等原团队验收并确认回执后再切换。')
    return runtime_id


def prepare_chat(client, project, role, old, profile, model, target, stage, checkpoint, *, focus=False):
    agent, chat_model, effort = target
    pending = stage['roles'].setdefault(role, {})
    if pending.get('phase') == 'submitted' and finished_without_tab(client, pending['session']):
        pending['phase'] = 'closed'
    if pending.get('phase') in {'failed', 'closed'}:
        stage.setdefault('failed_probes', {}).setdefault(role, []).append(pending)
        stage['roles'][role] = pending = {}
    previous_session = old.get('chat_session_id')
    if previous_session and pending.get('session') == previous_session:
        raise ValueError('启动回执指向原会话，请核对 Orca 的新标签页。')
    if not pending:
        pending['phase'] = 'launching'
        state.write(checkpoint, stage)
        workspace = client.bound['worktree_selector'].removeprefix('id:')
        response = client.launch_chat(agent, chat_model, workspace, focus=focus or role == 'main', effort=effort)
        result = response.get('result', {})
        outcome = result.get('outcome', {})
        session_id = outcome.get('sessionId')
        if (result.get('worktreeId') != workspace or outcome.get('kind') != 'structured'
                or not session_id or session_id == previous_session):
            raise OrcaError('Orca 未返回目标工作区的聊天会话。请检查 Orca 中的启动结果。')
        pending.update(phase='launched', session=session_id, launch=response)
        state.write(checkpoint, stage)
    prompt = (f'This is the SuperARIS {role} chat for the existing project {project}. '
              'For your next assignment, first use .aris/workbench/RECOVERY.md and your role navigation '
              'to recover the saved state. Wait for a new assignment before resuming any work. '
              f'For this setup turn, do not call tools and reply exactly: {READY}')
    new_submission = pending['phase'] == 'launched'
    if new_submission:
        pending['phase'] = 'submitting'
        state.write(checkpoint, stage)
        receipt = client.send_chat('orca_session_id:' + pending['session'], prompt)
        pending.update(phase='submitted', receipt=receipt)
        state.write(checkpoint, stage)
    if pending['phase'] != 'submitted':
        raise ValueError(f'{routes.ROLES[role]}的聊天启动回执未确认。请先在 Orca 核对这个标签页。')
    handle = 'orca_session_id:' + pending['session']
    if new_submission or not probe_answered(client, handle, prompt):
        try:
            wait = client.call('agent', 'wait', pending['receipt']['requestId'], '--timeout', '90', timeout=100)['result']
        except OrcaError as exc:
            wait = exc.response.get('result', {})
            if wait.get('status') != 'timed_out':
                raise
        if wait.get('status') == 'done' and wait.get('outcome') == 'failure' and wait.get('orcaSessionId') == pending['session']:
            pending.update(phase='failed', wait=wait)
            state.write(checkpoint, stage)
            raise ValueError(f'{routes.ROLES[role]}的聊天启动测试失败。请检查 Orca 的错误详情，修正后可重新切换。')
        if not probe_answered(client, handle, prompt):
            if routes.antigravity_disabled(str(client.call('agent', 'read', handle, '--limit', '8').get('result', {}))):
                pending['phase'] = 'failed'
                state.write(checkpoint, stage)
                if profile.id == routes.GOOGLE_SUBSCRIPTION:
                    raise ValueError('Antigravity 原生聊天返回账号停用提示。请在官方客户端核对登录状态。')
                raise ValueError(f'{routes.ROLES[role]}的中转返回上游账号停用提示。可测试并应用另一条供应商线路。')
            raise ValueError(f'{routes.ROLES[role]}的聊天测试尚未完成。再次切换会继续等待这条请求。')
    if agent == 'claude' and claude_route.applies(role, profile):
        claude_route.require_verified(project, profile)
    record = {key: value for key, value in old.items() if key not in TERMINAL_FIELDS}
    record.update(pane_id=handle, chat_session_id=pending['session'], chat_agent=agent, chat_model=chat_model,
                  chat_effort=effort, harness=profile.agent, requested_model=model, provider=profile.label,
                  provider_endpoint=profile.endpoint, provider_route_confirmed=True, launch_receipt=pending['launch'],
                  delivery={'phase': 'chat_ready', 'receipt': pending['receipt']})
    if profile.source != 'official':
        record['credential'] = {'profile': profile.key, 'fingerprint': routes.key_fingerprint(routes._secret(profile))}
    try:
        return client.verify_owner(record, project)
    except OrcaError:
        if not finished_without_tab(client, pending['session']):
            raise
        pending['phase'] = 'closed'
        state.write(checkpoint, stage)
        raise ValueError(f'{routes.ROLES[role]}的新对话已回复测试，但 Orca 中的标签页已关闭。'
                         '再次应用可重新打开并验证新对话。') from None


def finished_without_tab(client, session):
    handle = 'orca_session_id:' + session
    try:
        location = client.call('agent', 'show', handle).get('result', {})
        if (location.get('orcaSessionId') != session or location.get('kind') != 'chat'
                or location.get('places') != []):
            return False
        transcript = client.call('agent', 'read', handle, '--limit', '2').get('result', {})
        return transcript.get('orcaSessionId') == session and transcript.get('state') == 'done'
    except OrcaError:
        return False  # An unavailable runtime is not proof that the tab was closed.


def probe_answered(client, handle, prompt):
    # Some Pi turns commit a finished transcript before the wait route can attest the turn.
    transcript = client.call('agent', 'read', handle, '--limit', '20')['result']
    if transcript.get('state') != 'done' or handle != 'orca_session_id:' + str(transcript.get('orcaSessionId')):
        return False
    matching_turn = False
    for entry in transcript.get('entries', []):
        if entry.get('role') == 'user':
            matching_turn = (entry.get('text') or '').strip() == prompt
        elif matching_turn and entry.get('role') == 'assistant' and (entry.get('text') or '').strip() == READY:
            return True
    return False


def switch(project, choices, progress):
    root = state.directory(project)
    source_roles(runtime.binding(project))
    try:
        lock = FileLock(root / 'chat-switch.lock', blocking=False).acquire()
    except LockBusy as exc:
        raise ValueError('该项目正在切换交互界面。') from exc
    try:
        return _switch(project, root, choices, progress)
    finally:
        lock.release()


def _switch(project, root, choices, progress):
    bound = runtime.binding(project)
    old = source_roles(bound)
    client = Orca(project, bound=bound)
    check_idle(client, project, old)
    routes.check_official_account(client, choices)
    targets = native_chat.prepare(client, choices)
    checkpoint = root / 'chat-switch.json'
    expected = {'source': {role: [record['pane_id'], record['process_incarnation']] for role, record in old.items()},
                'targets': {role: [profile.digest, *targets[role]] for role, (profile, _) in choices.items()}}
    stage = state.read(checkpoint, {**expected, 'roles': {}})
    if any(stage.get(key) != value for key, value in expected.items()):
        raise ValueError('已有切换记录对应其他会话或模型。请先用原配置完成这次切换。')
    chats = {}
    for role, (profile, model) in choices.items():
        progress(f'正在验证{routes.ROLES[role]}的原生聊天…')
        chats[role] = prepare_chat(client, project, role, old[role], profile, model, targets[role], stage, checkpoint)

    check_idle(client, project, old)
    receiving = receiver.status(project)
    stopped = receiving['enabled'] and receiving['managed_process_alive']
    if stopped:
        receiver.stop(project)
    try:
        with quiet_listener(project), state.launch_lock(project):
            latest = runtime.binding(project)
            if latest != bound:
                raise ValueError('切换期间原团队记录发生变化，请检查项目后重试。')
            runtime_id = check_idle(client, project, old)
            for role, chat in chats.items():
                chats[role] = client.verify_owner(chat, project)
                if chats[role]['runtime_id'] != runtime_id:
                    raise ValueError('Orca 在切换时重启。请重新检查现有聊天后再切换。')
                if chats[role]['status'] not in {'idle', 'done'}:
                    raise ValueError(f'{routes.ROLES[role]}的新聊天仍有任务在运行，请等它完成后再切换。')
            state.write(root / 'launch.terminal-before-chat.json', bound)
            runtime.save_binding(project, {**latest, 'roles': chats})
    finally:
        if stopped:
            deadline = time.monotonic() + 6
            while receiver.status(project)['managed_process_alive'] and time.monotonic() < deadline:
                time.sleep(.1)
            receiver.ensure_receiver(project, enable=True)
        elif receiving['enabled'] and runtime.binding(project).get('roles') == chats:
            receiver.ensure_receiver(project)

    for role, record in chats.items():
        try:
            client.call('chat', 'rename', '--session', record['chat_session_id'],
                        '--name', f'SuperARIS · {routes.ROLES[role]} · {project.name}')
        except OrcaError:
            pass  # The durable identity is independent of the display title.
    runtime.attach(project)
    return '已将原项目接到三个 Orca 聊天。项目进度和原终端绑定记录已保留。'
