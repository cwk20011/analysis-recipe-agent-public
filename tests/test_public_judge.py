"""Local regression checks for public screening and consensus input verification."""
import copy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

import judge
from pipeline import Pipeline
from pipeline_repository import Repository, digest
from register_consensus_recipe import current_prompt_sha256
from recipe_approvals import recipe_sha256
from run_reviewed_batch import run as run_reviewed_batch
from settings import PUBLIC_JUDGES_FILE, PUBLIC_RELEASE_KIND


QUESTION = 'We tested whether the change increased bookings.'
BASIS = 'The study used real customer transactions.'
CFG = {'name': 'judge-a', 'provider': 'openai_compat', 'model': 'example-model'}
POST = {'id': 'a1b2c3d4e5f6', 'title': 'Experiment results', 'source': 'example',
        'url': 'https://example.org/experiment'}


def verdict(evidence):
    return judge.Verdict.model_validate({
        'scope': {'status': 'in_scope'},
        'conditions': {
            'question': {'status': 'pass', 'evidence': QUESTION},
            'evidence_basis': {'status': 'pass', 'kind': 'company_data', 'evidence': BASIS},
            'numeric_result': {'status': 'pass', 'evidence': evidence},
        },
        'question_types': ['A02'],
    })


def post(body=''):
    return dict(POST, text=' '.join([QUESTION, BASIS, body]).strip())


class PublicJudgeTests(unittest.TestCase):
    def test_present_quote_without_result_number_needs_review(self):
        for quote in ('Bookings improved significantly.', 'Bookings improved for group A02.'):
            with self.subTest(quote=quote):
                row = judge.score(post(quote), verdict(quote), {'A02'})
                condition = row['conditions']['numeric_result']
                self.assertTrue(condition['evidence_found'])
                self.assertFalse(condition['counted'])
                self.assertEqual(condition['status'], 'uncertain')
                self.assertEqual(row['screening_status'], 'needs_review')

    def test_signed_and_inconclusive_numbers_remain_eligible(self):
        for quote in ('Bookings changed by -1.8% (p = 0.24).', '예약은 ０건 증가했다.'):
            with self.subTest(quote=quote):
                row = judge.score(post(quote), verdict(quote), {'A02'})
                self.assertEqual(row['screening_status'], 'candidate')

    def test_image_result_requires_number_and_verified_result_kind(self):
        for kind, quote, expected in (
            ('reported_result', 'Bookings improved.', 'needs_review'),
            ('illustrative', 'Bookings rose by 3%.', 'needs_review'),
            ('method_validation', 'Prediction error fell by 3%.', 'candidate'),
        ):
            with self.subTest(kind=kind, quote=quote):
                images = {'state': 'reviewed', 'images': [{'kind': kind, 'transcription': quote}]}
                row = judge.score(post(), verdict(quote), {'A02'}, visual_context=images)
                self.assertEqual(row['conditions']['numeric_result']['evidence_origin'],
                                 'verified_image_transcription')
                self.assertEqual(row['screening_status'], expected)

    def test_optional_fields_do_not_keep_forced_evidence(self):
        quote = 'Bookings rose by 3%.'
        response = verdict(quote)
        response.scope.status = 'uncertain'
        response.scope.evidence = QUESTION
        response.follow_up_action.evidence = BASIS
        row = judge.score(post(quote), response, {'A02'})
        self.assertEqual(row['scope']['evidence'], '')
        self.assertEqual(row['follow_up_action']['evidence'], '')
        self.assertIsNone(row['follow_up_action']['evidence_found'])

    def test_pipeline_and_registration_share_public_prompt_and_validate_cached_numbers(self):
        source = post('Bookings rose by 3%. Bookings improved.')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('config/question_types.yaml', 'prompts/judge.md'):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            (root / 'release-manifest.json').write_text(json.dumps({'bundle_kind': PUBLIC_RELEASE_KIND}))
            raw = root / 'data/raw/posts.jsonl'
            raw.parent.mkdir(parents=True)
            raw.write_text(json.dumps(source) + '\n')

            def mock_complete(_, prompt):
                self.assertIn('Do not wrap it in Markdown code fences', prompt)
                payload = verdict('Bookings rose by 3%.').model_dump_json()
                return f'```json\n{payload}\n```'

            repo = Repository(root, complete=mock_complete)
            screened = repo.screen(source, CFG)
            self.assertEqual(screened['prompt_version'], 'judge_v4')
            self.assertEqual(screened['judge_config_sha256'], digest(CFG))
            self.assertEqual(screened['screening_status'], 'candidate')
            self.assertEqual(repo.vote_state(source, CFG, screened), 'cached')
            self.assertEqual(current_prompt_sha256(source['id'], source['url'], 'judge_v4', root),
                             screened['prompt_sha256'])

            no_number = copy.deepcopy(screened)
            no_number['conditions']['numeric_result']['evidence'] = 'Bookings improved.'
            self.assertEqual(repo.vote_state(source, CFG, no_number), 'review')
            no_number['conditions']['numeric_result']['evidence'] = None
            self.assertEqual(repo.vote_state(source, CFG, no_number), 'review')
            other_prompt = dict(screened, prompt_sha256='0' * 64)
            self.assertEqual(repo.vote_state(source, CFG, other_prompt), 'review')


    def test_two_mock_votes_require_matching_measurements_before_registration(self):
        cases = (
            ('Bookings rose by 3%.', 'Bookings rose by 3%.', ['3'], True),
            ('CTR-3%', 'CTR +3%', ['+3%'], False),
            ('P95-3%', 'P95 +3%', ['+3%'], False),
            ('D7-3%', 'D7 +3%', ['+3%'], False),
            ('Revenue was $3 million.', 'Revenue was $3 billion.', ['$3'], False),
            ('Weight was 3 kg.', 'Weight was 3 g.', ['3'], False),
            ('전환율 3% 포인트 상승', '전환율 3% 상승', ['3%'], False),
            ('전환율 3% p 상승', '전환율 3% 상승', ['3%'], False),
            ('Delay: 3s', '응답 시간이 3시간으로 바뀌었다.', ['3'], False),
            ('비용 3만원', '비용 3억원', ['3'], False),
            ('Latency fell to 300 ms.', '응답 시간이 300ms로 줄었다.', ['300ms'], True),
            ('Latency fell to 300 ms.', '응답 시간이 300 ms로 줄었다.', ['300ms'], True),
            ('The AUC was 0.84.', 'AUC는 0.84였다.', ['0.84'], True),
            ('The AUC was 0.84.', 'AUC는 0.84이다.', ['0.84'], True),
            ('The AUC was 0.84.', 'AUC는 0.84로 나타났다.', ['0.84'], True),
            ('비용 3만 원', '비용 3만원으로 줄었다.', ['3만원'], True),
        )
        for quote, claim, numbers, should_register in cases:
            with self.subTest(quote=quote, claim=claim):
                self._review_and_register(quote, claim, numbers, should_register)

    def _review_and_register(self, quote, claim, numbers, should_register):
        source = post(quote)
        item_id = source['id']
        files = (
            '.gitignore', 'config/question_types.yaml', 'prompts/judge.md', 'release-manifest.json',
            'web/app.js', 'web/index.html', 'web/style.css', 'web/search_core.js',
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in files:
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            if shutil.which('git'):
                subprocess.run(['git', 'init', '-q', str(root)], check=True)
                subprocess.run(['git', '-C', str(root), 'add', '--', '.'], check=True)
                initial_status = subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain'])
            (root / PUBLIC_JUDGES_FILE).write_text(json.dumps({
                'active': ['judge-a', 'judge-b'],
                'judges': [dict(CFG, name=f'judge-{suffix}', model=f'example-{suffix}',
                                base_url='https://example.org/v1') for suffix in ('a', 'b')],
            }))
            raw = root / 'data/raw/posts.jsonl'
            raw.parent.mkdir(parents=True)
            raw.write_text(json.dumps(source) + '\n')

            calls = []

            def mock_complete(cfg, _prompt):
                calls.append(cfg['name'])
                return verdict(quote).model_dump_json()

            pipeline = Pipeline(root, complete=mock_complete)
            self.assertEqual(pipeline.plan([item_id])['jobs'][item_id]['status'], 'awaiting_screening')
            screened = pipeline.execute('screen', [item_id], allow_paid=True, max_calls=2)
            self.assertEqual(screened['jobs'][item_id]['status'], 'awaiting_recipe')
            draft = {
                'id': item_id, 'source': source['source'], 'source_url': source['url'],
                'published': '2026-01-01', 'title': source['title'], 'case_summary': 'Synthetic A/B test',
                'approach': ['Compare experiment groups'], 'evidence': [{'claim': claim, 'context': 'Synthetic'}],
                'question_types': ['A02'], 'recipe': {
                    'when_to_use': 'Compare a treatment to control', 'required_inputs': ['group outcomes'],
                    'steps': ['Compare outcomes'], 'validation': ['Check the sample'],
                    'outputs_and_cautions': {'outputs': ['comparison'], 'cautions': ['Synthetic only']},
                },
            }
            review_dir = root / 'data/review'
            review_dir.mkdir(parents=True)
            (review_dir / 'draft.json').write_text(json.dumps(draft))
            review = {
                'id': item_id, 'draft': 'data/review/draft.json', 'source_url': source['url'],
                'raw_text_sha256': sha256(source['text'].encode()).hexdigest(),
                'recipe_sha256': recipe_sha256(draft), 'checked_by': 'test-fixture', 'checked_at': '2026-01-01',
                'source_check': {'url': source['url'], 'method': 'live_source_read', 'note': 'Synthetic source'},
                'design': 'reported_experiment', 'limitations': ['Synthetic example'],
                'claims': [{'index': 0, 'start': source['text'].index(quote), 'end': len(source['text']),
                            'numbers': numbers, 'interpretation': 'Reported synthetic effect'}],
            }
            manifest = review_dir / 'review.json'
            manifest.write_text(json.dumps({'reviews': [review]}))
            with patch('llm.complete', side_effect=AssertionError('Unexpected external model call')):
                if should_register:
                    registered = run_reviewed_batch(manifest, 'register', execute=True, root=root)
                    self.assertEqual(registered['jobs'][item_id]['status'], 'registered')
                    self.assertEqual(registered['paid_calls_reserved'], 0)
                else:
                    with self.assertRaisesRegex(ValueError, '부호·단위·순서'):
                        run_reviewed_batch(manifest, 'register', execute=True, root=root)
                    self.assertFalse((root / 'data/recipes/recipes.jsonl').exists())
            self.assertEqual(calls, ['judge-a', 'judge-b'])
            if shutil.which('git'):
                self.assertEqual(subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain']),
                                 initial_status)

if __name__ == '__main__':
    unittest.main()
