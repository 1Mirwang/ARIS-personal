"""Exercise the published skill and media cache in temporary projects only."""
from argparse import Namespace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ORCA = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ORCA), str(ORCA / 'aris-idea-proposal/scripts')]
import idea_round
import media_cache


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.requirements = self.root / 'notes/test/REQUIREMENTS.md'
        self.requirements.parent.mkdir(parents=True)
        self.requirements.write_text('Initial scope', encoding='utf-8')
        (self.root / 'brief.md').write_text('Shared evidence', encoding='utf-8')
        self.step('init', file='brief.md')

    def step(self, action, **kwargs):
        return idea_round.main(Namespace(project=self.root, run='test', action=action, **kwargs))

    def test_requirements_versions(self):
        opts = dict(role='writer', task='Write draft', file=None, known_version=1)
        self.assertEqual(self.step('handoff', **opts)['text'], 'Write draft')
        self.requirements.write_text('Updated scope', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.step('handoff', **opts)
        self.step('requirements-update', reason='User clarified scope')
        self.assertIn('v2', self.step('handoff', **opts)['text'])
        self.assertEqual(self.step('bundle')['requirements']['text'], 'Updated scope')

    def test_cross_review_veto_and_handoff(self):
        for round_id in range(1, 4):
            with self.assertRaises(ValueError):
                self.step('proposal', role='engineer', file='brief.md')
            for action in ('proposal', 'comment', 'fusion'):
                for role in idea_round.ROLES:
                    path = self.root / f'{action}-{role}.md'
                    path.write_text(f'{round_id} {action} {role}', encoding='utf-8')
                    self.step(action, role=role, file=path.name)
                    if action == 'proposal' and role == 'main':
                        self.assertNotIn('drafts', self.step('bundle'))
                if action == 'proposal':
                    with self.assertRaises(ValueError):
                        self.step('route', choice='review', reason='Too early')
            self.step('route', choice='review', reason='All revisions ready')
            self.assertEqual(self.step('bundle')['proposals']['A']['text'], f'{round_id} fusion main')
            for candidate, author in idea_round.AUTHORS.items():
                with self.assertRaises(ValueError):
                    self.step('review', role=author, candidate=candidate, file='brief.md')
                for role in idea_round.ROLES:
                    if role != author:
                        self.step('review', role=role, candidate=candidate, file='brief.md')
            for role in idea_round.ROLES:
                state = self.step('vote', role=role, choice='select', reason='Ranked alternatives',
                                  rank='B,A,C' if role == 'main' else 'A,B,C')
            if round_id == 1:
                self.assertEqual(state['phase'], 'collect')
            else:
                self.assertEqual(state['candidate'], 'A')
                self.assertEqual(state['phase'], 'main-check')
                self.step('main-check', choice='veto' if round_id == 2 else 'pass', reason='Scope check')
        result = self.step('finish', file='fusion-writer.md')
        self.assertEqual(result['phase'], 'done')
        self.assertEqual(Path(result['proposal']).read_text(encoding='utf-8').strip(), '3 fusion writer')
        log = json.loads(Path(result['decisions']).read_text(encoding='utf-8'))
        self.assertEqual(len(log['rounds']), 3)

    def test_media_is_scoped_to_project(self):
        for name in ('alpha', 'beta'):
            project = self.root / name
            body = b'GIF89a' + name.encode()
            file = media_cache.store(project, 'image', 'same-id', [body])
            self.assertEqual(file, project / 'outputs/media/same-id.gif')
            self.assertEqual(file.read_bytes(), body)
        with self.assertRaises(ValueError):
            media_cache.store(self.root, 'video', 'invalid', [b'not video'])


if __name__ == '__main__':
    unittest.main()
