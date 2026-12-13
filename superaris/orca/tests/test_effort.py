"""Offline regression tests. Run with the SuperARIS environment."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import claude_route
import effort
import native_relay
import routes


class MenuTests(unittest.TestCase):
    def test_model_change_never_reuses_invalid_level(self):
        self.assertEqual(effort.initial('claude', 'GLM-5.4', 'xhigh'), 'high')
        self.assertEqual(effort.initial('codex', 'Kimi-K3.1-Pro', 'medium'), 'high')
        self.assertEqual(effort.initial('gemini', 'gemini-4-carbon', 'max'), 'medium')
        self.assertEqual(effort.initial('claude', 'custom-unknown', 'high'), '')
        self.assertIsNone(effort.codex_catalog('custom-unknown', 'high', None))

    def test_protocols(self):
        for agent, model, expected in [
            ('codex', 'Kimi-K3.1-Pro', effort.THREE), ('claude', 'GLM-5.4', effort.THREE),
            ('codex', 'MiniMax-M4', effort.CLAUDE), ('claude', 'claude-fable-5-2', effort.CLAUDE),
            ('claude', 'claude-opus-5-5', effort.CLAUDE), ('gemini', 'gemini-4-carbon', ('low','medium','high'))
        ]:
            fields = effort.pi_fields(agent, model)
            self.assertEqual(tuple(v for v in fields['thinkingLevelMap'].values() if v), expected)
            if agent == 'claude':
                self.assertTrue(fields['compat']['forceAdaptiveThinking'])
            if agent == 'codex':
                entry = effort.codex_catalog(model, 'max', 64000)['models'][0]
                self.assertEqual(entry['default_reasoning_level'], 'max')
                self.assertEqual(tuple(v['effort'] for v in entry['supported_reasoning_levels']), expected)

    def test_disabled_and_unsupported_catalog_are_distinct(self):
        error = json.dumps(dict(type='control_response', response=dict(request_id='orca-model-discovery',
            subtype='error', error='Unsupported control request subtype: list_models'))).encode() + b'\n'
        def packet(rid, model):
            return json.dumps(dict(type='control_response', response=dict(request_id=rid, subtype='success',
                response=dict(commands=[], models=[dict(value=model, supportsEffort=True,
                    supportedEffortLevels=list(effort.CLAUDE))])))).encode() + b'\n'
        model = 'GLM-5.4'
        init = packet('orca-signin-discovery', model)
        for messages in ([error, init], [init, error], [packet('orca-model-discovery', model)]):
            result = [json.loads(line)['response'] for line in native_relay._claude_stream(messages, model)]
            row, = [v for v in result if v['request_id'] == 'orca-model-discovery']
            self.assertEqual(row['response']['models'][0]['supportedEffortLevels'], list(effort.THREE))
        other = error.replace(b'Unsupported control request subtype: list_models', b'Authentication required')
        self.assertEqual(list(native_relay._claude_stream([other, init], model))[0], other)
        self.assertEqual(list(native_relay._claude_stream([error], model)), [error])
        self.assertEqual(list(native_relay._claude_stream([error, packet('orca-signin-discovery', 'other')], model))[0], error)

    def test_team_needs_exact_model_and_levels(self):
        model = 'MiniMax-M4'
        entry = dict(id='opus', efforts=[dict(value=e) for e in effort.CLAUDE])
        client = SimpleNamespace(project=Path.cwd(), call=lambda *a, **kw: {'result': {'models': [entry]}})
        profile = routes.PRESETS['aiping-claude']
        self.assertFalse(claude_route.native(client, 'engineer', profile, model))
        entry.update(id=model)
        self.assertTrue(claude_route.native(client, 'engineer', profile, model))
        entry.update(id='GLM-5.4')
        self.assertFalse(claude_route.native(client, 'engineer', profile, 'GLM-5.4'))


if __name__ == '__main__':
    unittest.main()
