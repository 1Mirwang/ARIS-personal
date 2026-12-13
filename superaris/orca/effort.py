"""Resolve model capabilities independently of any user's initial selection."""
from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
import shutil


LEVELS = ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
CLAUDE = ('low', 'medium', 'high', 'xhigh', 'max')
THREE = ('low', 'high', 'max')
# Exact IDs only. Do not advertise the harness's generic menu for an unknown API.
FALLBACK = {
    'minimax-m4': CLAUDE,
    'kimi-k3': THREE, 'kimi-k3.1-pro': THREE, 'kimi-k3.1-pro-highspeed': THREE,
    'glm-5.4': THREE, 'glm-5.3': THREE, 'glm-5.3-flash': THREE,
    'claude-fable-5-2': CLAUDE, 'claude-opus-5-5': CLAUDE,
    'gemini-4-carbon': ('low', 'medium', 'high'),
    'gpt-6.3-astra': CLAUDE, 'gpt-6.2-astra': CLAUDE,
}


@lru_cache(maxsize=1)
def catalog():
    # Load only the vendor's own records, never a different reseller's mapping.
    root = Path(os.environ.get('APPDATA', '')) / 'npm'
    binary = shutil.which('pi.cmd') or shutil.which('pi')
    roots = [root] + ([Path(binary).parent] if binary else [])
    suffix = 'node_modules/@earendil-works/pi-coding-agent/node_modules/@earendil-works/pi-ai/dist/providers/data'
    directory = next((p / suffix for p in roots if (p / suffix).is_dir()), None)
    records = {}
    if directory:
        for vendor in ('anthropic', 'google', 'openai', 'moonshotai', 'minimax', 'zai', 'deepseek'):
            try:
                groups = json.loads((directory / (vendor + '.json')).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            for group in groups.values() if isinstance(groups, dict) else ():
                for row in group.values() if isinstance(group, dict) else ():
                    if not isinstance(row, dict) or not isinstance(row.get('id'), str):
                        continue
                    mapping = row.get('thinkingLevelMap')
                    adaptive = (row.get('compat') or {}).get('forceAdaptiveThinking')
                    if not row.get('reasoning') or not (isinstance(mapping, dict) or adaptive):
                        continue
                    mapping = mapping or {}
                    # Pi fills in missing off..high entries. Exclude synthetic aliases
                    # such as Anthropic's minimal -> low and explicitly disabled levels.
                    allowed = []
                    for level in LEVELS:
                        if level == 'minimal' and adaptive:
                            continue
                        wire = mapping.get(level, level if level not in ('max', 'xhigh') else None)
                        if wire == level or (level == 'off' and wire == 'none'):
                            allowed.append(level)
                    if allowed:
                        records[row['id'].casefold()] = tuple(allowed)
    return {**FALLBACK, **records}


def levels(agent, model):
    key = model.strip().casefold()
    values = catalog().get(key, ())
    if agent == 'gemini':
        if not key.startswith(('gemini-', 'gemma-')):
            return ()
        return tuple(v for v in values if v != 'max')
    if agent == 'claude':
        return tuple(v for v in values if v in CLAUDE)
    return values


def initial(agent, model, preferred=''):
    allowed = levels(agent, model)
    preferred = 'off' if preferred == 'none' else preferred
    if preferred in allowed:
        return preferred
    if not allowed:
        return ''
    first = 'medium' if agent == 'gemini' else 'high'
    return first if first in allowed else allowed[0]


def pi_fields(agent, model):
    allowed = levels(agent, model)
    if not allowed:
        return {'reasoning': False}
    mapping = {v: ('none' if v == 'off' and agent == 'codex' else v) if v in allowed else None
               for v in LEVELS}
    result = {'reasoning': True, 'thinkingLevelMap': mapping}
    if agent == 'claude':
        # Without this Pi silently uses a token budget, ignoring output_config.effort.
        result['compat'] = {'forceAdaptiveThinking': True}
    return result


def codex_catalog(model, preferred, context):
    allowed = levels('codex', model)
    if not allowed:
        return None
    def wire(level):
        return 'none' if level == 'off' else level
    return {'models': [{
        'slug': model, 'display_name': model, 'description': 'SuperARIS · ' + model,
        'default_reasoning_level': wire(initial('codex', model, preferred)),
        'supported_reasoning_levels': [{'effort': wire(v), 'description': v.title()} for v in allowed],
        'shell_type': 'unified_exec', 'visibility': 'list', 'supported_in_api': True, 'priority': 0,
        'base_instructions': 'You are Codex, a coding agent. Follow the user and project instructions.',
        'truncation_policy': {'mode': 'tokens', 'limit': 10000},
        'input_modalities': ['text'], 'context_window': context or 128000,
        'support_verbosity': False, 'experimental_supported_tools': [],
    }]}
