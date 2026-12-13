"""Resolve a user-selected image or an original attachment in the bound Orca chat."""

import base64
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3

import media_cache


MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp'}
SESSION_ID = re.compile(r'[a-f0-9-]{36}', re.I)


def local_image(path):
    with path.open('rb') as stream:
        data = stream.read(20_000_001)
    if len(data) > 20_000_000:
        raise ValueError('本地参考图超过 20 MB。请换成较小的 PNG、JPEG 或 WebP。')
    mime = MIME.get(media_cache._suffix('image', data))
    if not mime:
        raise ValueError('本地参考图需要 PNG、JPEG 或 WebP。')
    return f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')


def attachments(config, *, most_recent_message):
    session = config.get('orcaSession') or os.environ.get('ORCA_AGENT_SESSION_ID', '')
    if not SESSION_ID.fullmatch(session):
        return []
    orca_home = Path(config.get('orcaHome') or os.environ.get('ORCA_USER_DATA_PATH') or
                     str(Path(os.environ['APPDATA']) / 'Orca')).resolve()
    database = orca_home / 'agent-session-domain.db'
    if not database.is_file():
        return []
    count = 1 if most_recent_message else 30
    try:
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=2)) as connection:
            rows = connection.execute("SELECT payload_json FROM journal_items WHERE session_id = ? "
                                      "AND message_role = 'user' AND hidden = 0 "
                                      "ORDER BY json_extract(payload_json, '$.observedAt') DESC, ordinal DESC LIMIT ?",
                                      (session, count)).fetchall()
    except (sqlite3.Error, OSError):
        return []
    for (raw,) in rows:
        paths = []
        for block in json.loads(raw).get('body', {}).get('blocks', []):
            if block.get('type') != 'image-ref':
                continue
            # User message records can point to a pasted copy in Orca's store
            # or the original file that the user added in the local composer.
            location = block.get('path')
            path = Path(location) if isinstance(location, str) else Path()
            if path.is_absolute() and not path.drive.startswith('\\'):
                try:
                    path = path.resolve(strict=True)
                    if not path.drive.startswith('\\') and path.is_file():
                        if path not in paths:
                            paths.append(path)
                        continue
                except (OSError, RuntimeError, ValueError):
                    pass
            raise ValueError('最新的参考图附件无法读取。请在 Orca 对话框里重新附上原图。')
        if paths:
            return paths
    return []


def resolve(config, args):
    if args.text_only:
        if args.reference or args.attachment:
            raise ValueError('纯文生与参考图只能选一种。')
        return '', ''
    if args.reference and args.attachment:
        raise ValueError('请指定一个本地参考图、HTTPS 链接或会话附件。')
    if args.reference:
        if args.reference.startswith('https://'):
            return args.reference, ''
        expected = config.get('referenceFile')
        requested = Path(config['project']) / args.reference
        path = requested.resolve()
        if not path.is_relative_to(Path(config['project']).resolve()) and path != (Path(expected).resolve() if expected else None):
            raise ValueError('请使用项目内的图片路径，或把项目外的参考图作为 Orca 对话附件发送。')
        return local_image(path), path.name
    attached = attachments(config, most_recent_message=args.attachment != 'latest')
    if args.attachment and not attached:
        raise ValueError('当前对话没有可读取的原图附件。请在 Orca 对话框里附上原图，或用 @ 引用项目内的图片。')
    if len(attached) > 1:
        raise ValueError('这条消息有多张原图。请只附上想用的那一张，再发送生成指令。')
    path = attached[0] if attached else Path(config['referenceFile']) if config.get('referenceFile') else None
    return (local_image(path), path.name) if path else ('', '')
