"""Project media conversations and provider-specific generation requests."""

import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import time
from urllib.parse import quote, urlsplit

from superaris import state
from superaris.orca import Orca, OrcaError
from superaris.platform import FileLock, LockBusy
import routes
import media_cache


BASE = routes.PRESETS['aiping-codex'].endpoint
API_CHOICES = {'aiping-codex': 'aiping', 'aiping-claude': 'aiping', 'relay-codex': 'relay'}
RATIOS = ('16:9', '9:16', '1:1', '4:3', '3:4')
MODELS = {
    'aiping': {
        'image': [
            {'id': 'Doubao-Seedream-5.5', 'label': 'Seedream 5.5', 'sizes': ('1K', '1.5K', '2K'), 'reference': True},
            {'id': 'MiniMax-H3-Image', 'label': 'MiniMax H3 Image', 'sizes': ('1K', '2K', '4K'), 'reference': True},
        ],
        'video': [
            {'id': '即梦视频生成 3.0 Pro', 'label': '即梦视频 3.0 Pro', 'seconds': ('5', '10'), 'ratios': RATIOS, 'reference': True},
            {'id': 'ViduQ3-Pro', 'label': 'Vidu Q3 Pro', 'seconds': ('5',), 'ratios': RATIOS, 'reference': True},
            {'id': 'ViduQ3-Turbo', 'label': 'Vidu Q3 Turbo', 'seconds': ('5',), 'ratios': RATIOS, 'reference': True},
        ],
    },
    'relay': {
        'image': [{'id': 'gpt-image-1.5', 'label': '自定义图像模型', 'custom': True,
                   'sizes': ('1024x1024', '1536x1024', '1024x1536')}],
        'video': [{'id': 'sora-2', 'label': '自定义视频模型', 'custom': True, 'seconds': ('4', '8', '12'),
                   'sizes': ('1280x720', '720x1280')}],
    },
}
RUN_ID = re.compile(r'[0-9a-f-]{36}', re.I)
TASK_ID = re.compile(r'[a-zA-Z0-9_*.:-]{1,200}')
VIDEO_STATES = {'queued', 'in_progress', 'completed', 'failed', 'cancelled', 'expired'}
VIDU_STATES = {'created': 'queued', 'queueing': 'queued', 'processing': 'in_progress',
               'success': 'completed', 'failed': 'failed', 'cancelled': 'cancelled'}
INLINE_REFERENCE_ADAPTERS = {'seedream', 'vidu', 'jimeng'}


def _cards(profiles):
    return [p for p in profiles if p.preset in API_CHOICES and not p.role]


def catalog(profiles):
    return {'profiles': [{'id': p.key, 'label': p.label, 'ready': p.ready, 'route': API_CHOICES[p.preset]}
                        for p in _cards(profiles)], 'models': MODELS}


def model_spec(route, kind, model, protocol=''):
    if kind not in {'image', 'video'} or not (1 <= len(model) <= 128 and model.isprintable()):
        raise ValueError('请选择媒体类型并输入有效的媒体模型 ID。')
    choices = MODELS[route][kind]
    if route == 'relay':
        if not routes.MODEL.fullmatch(model):
            raise ValueError('请填写新中转提供的模型 ID。')
        return 'relay', choices[0]
    match = next((row for row in choices if row['id'] == model), None)
    if kind == 'image':
        if match:
            return ('seedream' if model == 'Doubao-Seedream-5.5' else 'minimax'), match
        return 'aiping-image', {}
    if (protocol or ('vidu' if model.lower().startswith('vidu') else 'jimeng')) == 'vidu':
        return 'vidu', match if match and model.startswith('Vidu') else choices[1]
    if protocol in ('', 'jimeng'):
        return 'jimeng', choices[0]
    raise ValueError('请选择 AI Ping 视频接口。')


def _project(value):
    path = Path(str(value or '').strip())
    if not path.is_absolute() or path.drive.startswith('\\\\') or not path.is_dir():
        raise ValueError('请选择已存在的本机项目文件夹。')
    return path.resolve()


def _folder(project):
    key = hashlib.sha256(os.path.normcase(str(project)).encode()).hexdigest()
    return routes.DATA / 'media' / 'projects' / key


def projects(preferred, current=None):
    try:
        data = Orca(routes.OUTPUTS).call('worktree', 'list', '--limit', '200', timeout=12)['result']
        worktrees = [row for row in data.get('worktrees', [])
                     if row.get('hostId') == 'local' and not row.get('isArchived') and not row.get('isBare')]
    except (OrcaError, OSError, KeyError):
        worktrees = []
    candidates = {}
    focused = ''
    for row in [*([current] if current else []), {'path': preferred}, *worktrees]:
        try:
            path = _project(row.get('path'))
        except (ValueError, OSError):
            continue
        if row is current:
            focused = str(path)
        candidates[str(path)] = {'path': str(path), 'label': row.get('displayName') or row.get('name') or path.name or str(path)}
    return {'projects': list(candidates.values()), 'current': focused}


def _run_path(project, run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError('媒体对话记录编号无效。')
    return _folder(project) / f'{run_id}.json'


def _read(path):
    try:
        value = state.read(path, {})
        if isinstance(value, dict):
            return value
    except (OSError, ValueError):
        pass
    return {}


def _visible(run):
    if run.get('url') and not _https_url(run['url']):
        run = {k: v for k, v in run.items() if k != 'url'}
    return run


def history(payload):
    project = _project(payload.get('project'))
    records = [_visible(_read(path)) for path in _folder(project).glob('*.json') if RUN_ID.fullmatch(path.stem)]
    for run in records:
        if run.get('status') == 'submitting' and time.time() - run.get('created', 0) > 180:
            run.update(status='unknown', detail='提交结果未确认，请先查看供应商调用记录。')
    records = sorted((run for run in records if run.get('id')), key=lambda run: run.get('created', 0))
    cursor = payload.get('before')
    if cursor:
        end = next((i for i, run in enumerate(records) if run['id'] == cursor), len(records))
        records = records[:end]
    return {'project': str(project), 'runs': records[-16:], 'more': len(records) > 16}


def _credential(profile_id):
    profile = next((p for p in _cards(routes.profiles()) if p.key == profile_id and p.ready), None)
    if profile is None:
        raise ValueError('请先保存所选 API 的共享 Key。')
    route = API_CHOICES[profile.preset]
    base = BASE if route == 'aiping' else routes.RELAY
    headers = {'Authorization': f'Bearer {routes._secret(profile)}'}
    if route == 'relay':
        headers.update(routes.RELAY_HEADER)
    return profile, route, base, headers


def _https_url(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or any(c.isspace() or ord(c) < 32 for c in value):
        return ''
    try:
        url = urlsplit(value)
        if url.scheme == 'https' and url.hostname and url.username is None and url.password is None:
            return value
    except ValueError:
        pass
    return ''


def _message(value, headers):
    if isinstance(value, dict):
        value = value.get('message') or value.get('msg') or value.get('detail')
    secret = headers['Authorization'].removeprefix('Bearer ')
    return ' '.join(value.replace(secret, '[已隐藏]').split())[:300] if isinstance(value, str) else ''


class UpstreamError(ValueError):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(f'供应商返回 HTTP {status}。' + (f' {detail}' if detail else ''))


class UnknownSubmission(ValueError):
    pass


def _multipart(payload):
    boundary = hashlib.sha256(os.urandom(16)).hexdigest()
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
             for name, value in payload.items()]
    return (''.join(parts) + f'--{boundary}--\r\n').encode(), f'multipart/form-data; boundary={boundary}'


def _request(base, path, headers, payload=None, *, multipart=False, image=False):
    url = urlsplit(base)
    data, content_type = _multipart(payload) if multipart else (json.dumps(payload).encode(), 'application/json')
    connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=150 if image else 20)
    try:
        connection.request('GET' if payload is None else 'POST', url.path + path, body=None if payload is None else data,
                           headers={**headers, 'Content-Type': content_type, 'Accept': 'application/json'})
        response = connection.getresponse()
        status = response.status
        limit = 25_000_000 if image and 200 <= status < 300 else 256_000
        raw = response.read(limit + 1)
    except (OSError, http.client.HTTPException) as exc:
        if payload is not None:
            raise UnknownSubmission('提交结果未确认，请先查看供应商调用记录。') from exc
        raise ValueError('暂时无法查询视频状态，请稍后重试。') from exc
    finally:
        connection.close()
    try:
        value = json.loads(raw) if len(raw) <= limit else None
    except (ValueError, UnicodeError):
        value = None
    if not 200 <= status < 300:
        detail = _message(value.get('error') or value, headers) if isinstance(value, dict) else ''
        raise UpstreamError(status, detail)
    if not isinstance(value, dict):
        raise (UnknownSubmission if payload is not None else ValueError)('供应商返回了无法识别的媒体响应。')
    if value.get('code') not in (None, 0, '0', 200, '200'):
        raise ValueError(_message(value.get('error') or value, headers) or '供应商未接受此媒体请求。')
    data = value.get('data')
    return data if isinstance(data, dict) else value


def _video_result(value, headers, adapter, task_id=None):
    reported_id = value.get('task_id') or value.get('id')
    if task_id is not None and reported_id not in (None, task_id):
        raise ValueError('供应商返回了另一项视频任务。')
    task_id = task_id or reported_id
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise UnknownSubmission('未收到有效的视频任务 ID，请先查看供应商调用记录。')
    status = value.get('state') if adapter == 'vidu' else value.get('status')
    if adapter == 'vidu' and isinstance(status, str):
        status = VIDU_STATES.get(status)
    result = {'taskId': task_id, 'status': status if isinstance(status, str) and status in VIDEO_STATES else 'unknown'}
    if result['status'] == 'completed':
        assets = value.get('creations')
        first = assets[0] if isinstance(assets, list) and assets and isinstance(assets[0], dict) else {}
        link = _https_url(first.get('url') if adapter == 'vidu' else value.get('video_url') or value.get('url'))
        if link:
            result['url'] = link
        elif adapter == 'relay':
            result['canSave'] = True
        else:
            result['detail'] = '任务已完成，供应商尚未返回下载地址。'
    if result['status'] == 'failed':
        result['detail'] = _message(value.get('error') or value.get('err_code'), headers) or '供应商未返回失败详情。'
    return result


def _image(base, headers, body, options, reference, adapter, path):
    endpoint = '/images/generations'
    if adapter == 'minimax':
        body.update(area=options['size'], response_format='url', output_format='png')
        if reference:
            body['images'] = [{'image_url': reference}]
            endpoint = '/images/edits'
    elif adapter == 'seedream':
        body.update(size=options['size'], output_format='png', response_format='url')
        if reference:
            body['image'] = reference
    elif adapter == 'aiping-image':
        body['response_format'] = 'url'
    else:
        body['size'] = options['size']
    data = _request(base, endpoint, headers, body, image=True).get('data')
    first = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    link = _https_url(first.get('url'))
    if isinstance(first.get('b64_json'), str):
        try:
            content = base64.b64decode(first['b64_json'], validate=True)
        except ValueError:
            content = b''
        if content:
            try:
                suffix = media_cache._suffix('image', content)
                path.with_suffix(suffix).write_bytes(content)
                return {'status': 'completed', 'canSave': True, **({'url': link} if link else {})}
            except (ValueError, OSError):
                if not link:
                    return {'status': 'completed', 'cacheError': '已生成图片，但无法读取或写入返回的文件。'}
    if link:
        return {'status': 'completed', 'url': link}
    raise UnknownSubmission('供应商未返回可预览的图片，请先查看调用记录。')


def _video(base, headers, body, options, reference, adapter):
    endpoint = '/videos'
    if adapter == 'vidu':
        body.update(duration=int(options['seconds']), resolution='720p')
        if reference:
            body['images'] = [reference]
        else:
            body['aspect_ratio'] = options['ratio']
        endpoint = '/multimodal/vidu/videos/' + ('img2video' if reference else 'text2video')
    elif adapter == 'relay':
        body.update(seconds=options['seconds'], size=options['size'])
    else:
        body['seconds'] = int(options['seconds'])
        if reference:
            if reference.startswith('data:image/'):
                body['binary_data_base64'] = reference.split(',', 1)[1]
            else:
                body['img_url'] = reference
        else:
            body['aspect_ratio'] = options['ratio']
    return _video_result(_request(base, endpoint, headers, body, multipart=adapter == 'relay'), headers, adapter)


def generate(payload):
    project = _project(payload.get('project'))
    run_id = payload.get('id')
    path = _run_path(project, run_id)
    profile, route, base, headers = _credential(payload.get('profile'))
    kind = str(payload.get('kind') or '')
    model = str(payload.get('model') or '').strip()
    adapter, spec = model_spec(route, kind, model, payload.get('protocol', ''))
    prompt = str(payload.get('prompt') or '').strip()
    limit = {'即梦视频生成 3.0 Pro': 800, 'Doubao-Seedream-5.5': 600}.get(model, 5000)
    if not 1 <= len(prompt) <= limit:
        raise ValueError(f'请输入 1 到 {limit} 字的提示词。')
    reference = str(payload.get('reference') or '').strip()
    is_inline = reference.startswith(('data:image/png;base64,', 'data:image/jpeg;base64,', 'data:image/webp;base64,'))
    if reference and (not spec.get('reference') or not (_https_url(reference) or is_inline)):
        raise ValueError('所选模型需要兼容的图片附件、本地文件或 HTTPS 参考图链接。')
    if is_inline and adapter not in INLINE_REFERENCE_ADAPTERS:
        raise ValueError('此模型线路只接受 HTTPS 参考图。请选择支持本地图片的 Seedream、Vidu 或即梦线路。')
    options = {}
    for option, field in [('sizes', 'size'), ('seconds', 'seconds'), ('ratios', 'ratio')]:
        if option in spec:
            value = payload.get(field) or spec[option][0]
            if value not in spec[option]:
                raise ValueError('请在生成参数中选择此模型支持的尺寸、时长和比例。')
            options[field] = value
    body = {'model': model, 'prompt': prompt}
    record = {'id': run_id, 'created': time.time(), 'kind': kind, 'model': model, 'prompt': prompt,
              'profile': profile.key, 'provider': profile.label, 'status': 'submitting', 'adapter': adapter,
              'options': options, 'reference': payload.get('referenceLabel', '') if is_inline else reference}
    if payload.get('mediaSession'):
        record['mediaSession'] = payload['mediaSession']
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(path.with_suffix('.lock'), blocking=False):
            previous = _read(path)
            if previous:
                if payload.get('mediaSession') and previous.get('mediaSession') != payload['mediaSession']:
                    raise ValueError('这条生成记录不属于当前媒体会话。')
                return _visible(_cache_completed(project, path, previous))
            state.write(path, record)
            try:
                result = (_image(base, headers, body, options, reference, adapter, path) if kind == 'image'
                          else _video(base, headers, body, options, reference, adapter))
            except ValueError as exc:
                result = {'status': 'unknown' if isinstance(exc, UnknownSubmission) else 'failed', 'detail': str(exc)}
            if reference and result.get('status') not in ('failed', 'unknown'):
                record['referenceSubmitted'] = True
            record.update(result)
            state.write(path, record)
            return _visible(_cache_completed(project, path, record))
    except LockBusy as exc:
        raise ValueError('这条消息已在提交，请刷新对话查看进度。') from exc


def status(payload):
    project = _project(payload.get('project'))
    path = _run_path(project, payload.get('id'))
    record = _read(path)
    task_id = record.get('taskId')
    if record.get('kind') != 'video' or not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ValueError('该条消息没有可查询的视频任务。')
    _, _, base, headers = _credential(record['profile'])
    adapter = record['adapter']
    escaped = quote(task_id, safe='')
    endpoint = f'/multimodal/vidu/tasks/{escaped}/creations' if adapter == 'vidu' else f'/videos/{escaped}'
    with FileLock(path.with_suffix('.lock')):
        record = _read(path)
        if record.get('status') == 'completed' and media_cache.cached_file(project, 'video', path.stem):
            return _visible(_cache_completed(project, path, record))
        already_completed = record.get('status') == 'completed' and (record.get('url') or record.get('canSave'))
        try:
            result = _video_result(_request(base, endpoint, headers), headers, adapter, task_id)
        except UpstreamError as exc:
            if exc.status not in (404, 410):
                raise
            if already_completed:
                raise ValueError('供应商已无法重新查询这条视频。') from exc
            result = {'status': 'expired', 'detail': '供应商已找不到这项视频任务。'}
        if already_completed and result['status'] != 'completed':
            return _visible(record)
        record.pop('detail', None)
        record.update(result)
        state.write(path, record)
        return _visible(_cache_completed(project, path, record))


def _cache_completed(project, path, record):
    if record.get('status') != 'completed':
        return record
    kind = record['kind']
    try:
        file = media_cache.cached_file(project, kind, path.stem)
        if not file:
            sources = [path.with_suffix(suffix) for suffix in sorted(media_cache.IMAGE_SUFFIXES)] if kind == 'image' else []
            local = next((source for source in sources if source.is_file()), None)
            if local:
                with local.open('rb') as stream:
                    file = media_cache.store(project, kind, path.stem, iter(lambda: stream.read(256_000), b''))
            elif record.get('url'):
                with media_cache.asset_response(_https_url(record['url'])) as response:
                    file = media_cache.store(project, kind, path.stem, iter(lambda: response.read(256_000), b''))
            elif kind == 'video' and record.get('canSave'):
                with _video_asset(record) as response:
                    file = media_cache.store(project, kind, path.stem, iter(lambda: response.read(256_000), b''))
        if file:
            record['file'] = str(file)
            record['relativeFile'] = file.relative_to(project).as_posix()
            record['canSave'] = True
            record.pop('cacheError', None)
        elif not record.get('cacheError'):
            record['cacheError'] = '供应商尚未提供可下载的文件。'
    except (OSError, ValueError, RuntimeError) as error:
        record['cacheError'] = str(error)
    state.write(path, record)
    return record


def save(payload):
    import tkinter as tk
    from tkinter import filedialog

    project = _project(payload.get('project'))
    path = _run_path(project, payload.get('id'))
    if not path.is_file():
        raise ValueError('没有找到这条生成记录。')
    with FileLock(path.with_suffix('.lock')):
        record = _cache_completed(project, path, _read(path))
    source = media_cache.cached_file(project, record.get('kind'), path.stem)
    if record.get('status') != 'completed' or not source:
        raise ValueError(record.get('cacheError') or '这条消息没有可保存的文件。')
    suffix = source.suffix
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    try:
        filename = filedialog.asksaveasfilename(parent=root, initialdir=source.parent, defaultextension=suffix,
                                               initialfile=f'{path.stem[:8]}{suffix}', title='保存生成结果')
    finally:
        root.destroy()
    if not filename:
        return {'saved': False}
    target = Path(filename)
    temporary = target.with_name(target.name + f'.{os.getpid()}.part')
    try:
        shutil.copyfile(source, temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return {'saved': True}


def _video_asset(record):
    _, route, base, headers = _credential(record['profile'])
    task_id = record.get('taskId')
    if route != 'relay' or not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ValueError('该视频没有可调用的下载接口。')
    url = urlsplit(base)
    return media_cache.asset_response(f'{base}/videos/{quote(task_id, safe="")}/content',
                                      trusted=(url.scheme, url.hostname, url.port or 443), headers=headers)
