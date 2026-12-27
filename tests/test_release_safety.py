"""Regression checks for release-review privacy, evidence, and request limits."""
import asyncio
import json
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import Request, urlopen
import unittest
from unittest.mock import patch

import anthropic
import httpx2
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

import llm
import web_app
from export_site import export_portable
from measurements import Measurement, scan_measurements
from decimal import Decimal
from recipe_approvals import recipe_sha256
from recipe_review import validate_review
from research_flow import ResearchFlow


class ReleaseSafetyTests(unittest.TestCase):
    def test_http_research_transmits_only_explicit_public_query(self):
        transmissions = []
        question = '쿠폰 전환율 분석 팀 내부 메모'

        def search(q, types, limit):
            return {'question': q, 'sources': {
                k: {'status': 'ok', 'data': {'results': []}} for k in ('recipes', 'references')},
                'next_step': 'consider_web_search'}

        async def web(query):
            transmissions.append(query)
            return []

        flow = ResearchFlow(search=search, web=web)
        server = web_app.ThreadingHTTPServer(('127.0.0.1', 0), web_app.Handler)
        worker = Thread(target=server.serve_forever)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def send(operation, body):
            url = f'http://127.0.0.1:{server.server_port}/api/research/{operation}'
            request = Request(url, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
            with urlopen(request, timeout=5) as reply:
                return json.load(reply)

        cases = [
            ({}, {}, 'disabled_by_request'),
            ({}, {'web_query': '쿠폰 실험'}, 'disabled_by_request'),
            ({'allow_web': True}, {}, 'public_query_required'),
            ({'allow_web': True}, {'web_query': question}, 'public_query_required'),
            ({'allow_web': True}, {'web_query': '쿠폰 실험'}, 'ok'),
        ]
        with patch.object(web_app, 'flow', flow), patch.object(web_app.shared_search, 'public_demo_catalog', return_value=None):
            for options, query, expected in cases:
                with self.subTest(expected=expected, options=options, query=query):
                    started = send('start', {'question': question, **options})
                    reviewed = send('review', {'search_id': started['search_id'], 'recipe_ids': [],
                                               'reference_ids': [], 'sufficient': False, 'reason': '자료 부족', **query})
                    self.assertEqual(reviewed['web']['status'], expected)
        self.assertEqual(transmissions, ['쿠폰 실험'])

    def test_evidence_rejects_sign_unit_swaps_and_partial_spans(self):
        cases = [
            ('Bookings changed by -3%.', 'Bookings changed by +3%.', ['3'], None, False),
            ('Bookings changed by − 3%.', 'Bookings changed by +3%.', ['3'], None, False),
            ('Bookings changed by -3%.', 'Bookings changed by 3%.', ['3'], '3', False),
            ('Bookings changed by 3%.', 'Bookings changed by 3 percentage points.', ['3'], None, False),
            ('Bookings changed by 3%; cancellations by 5%.',
             'Bookings changed by 5%; cancellations by 3%.', ['3', '5'], None, False),
            ('Bookings changed by −3%.', 'Bookings changed by -3 percent.', ['-3%'], None, True),
            ('Bookings changed by 3%.', 'Bookings changed by 3%.', ['3'], None, True),
        ]
        url = 'https://example.org/article'
        for source, claim, numbers, start, allowed in cases:
            with self.subTest(source=source, claim=claim, start=start):
                post = {'id': 'sample', 'url': url, 'text': source}
                draft = {'id': 'sample', 'source_url': url, 'evidence': [{'claim': claim}]}
                review = {'id': 'sample', 'source_url': url,
                          'raw_text_sha256': sha256(source.encode()).hexdigest(), 'recipe_sha256': recipe_sha256(draft),
                          'checked_at': '2026-01-01', 'checked_by': 'fixture',
                          'source_check': {'method': 'live_source_read', 'url': url, 'note': 'fixture'},
                          'design': 'reported_experiment', 'limitations': ['fixture'],
                          'claims': [{'index': 0, 'start': source.index(start) if start else 0, 'end': len(source),
                                      'numbers': numbers, 'interpretation': 'fixture'}]}
                if allowed:
                    validate_review(post, draft, review)
                else:
                    with self.assertRaisesRegex(ValueError, '부호·단위·순서'):
                        validate_review(post, draft, review)

    def test_unfamiliar_unit_requires_review_and_superscript_has_validation_error(self):
        url = 'https://example.org/article'
        for quote, claim, number, error in (
            ('Latency: 300 ms.', 'Latency: 300furlong.', '300', '지원하지 않는 수치 단위'),
            ('Changes: 3furlong.', 'Changes: 3mystery.', '3', '지원하지 않는 수치 단위'),
            ('Bookings rose 3%.', 'Bookings rose 3%.', '³%', '부호와 수치'),
            ('Cost: USD 3.', 'Cost: EUR 3.', '3', '부호·단위·순서'),
        ):
            with self.subTest(quote=quote, claim=claim, number=number):
                post = {'id': 'sample', 'url': url, 'text': quote}
                draft = {'id': 'sample', 'source_url': url, 'evidence': [{'claim': claim}]}
                review = {'id': 'sample', 'source_url': url,
                          'raw_text_sha256': sha256(quote.encode()).hexdigest(), 'recipe_sha256': recipe_sha256(draft),
                          'checked_at': '2026-01-01', 'checked_by': 'fixture',
                          'source_check': {'method': 'live_source_read', 'url': url, 'note': 'fixture'},
                          'design': 'reported_experiment', 'limitations': ['fixture'],
                          'claims': [{'index': 0, 'start': 0, 'end': len(quote), 'numbers': [number],
                                      'interpretation': 'fixture'}]}
                with self.assertRaisesRegex(ValueError, error):
                    validate_review(post, draft, review)

    def test_review_catalog_measurement_language_is_supported(self):
        catalog = json.loads((ROOT / 'data/review-catalog.json').read_text(encoding='utf-8'))
        counts = [0, 0]
        for recipe in catalog['recipes']:
            for entry in recipe['evidence']:
                with self.subTest(recipe_id=recipe['id'], claim=entry['claim']):
                    parsed = scan_measurements(entry['claim'])
                    counts[0] += 1
                    counts[1] += bool(parsed)
        self.assertEqual(counts, [70, 66])
        self.assertEqual(scan_measurements('P95-3%'), [Measurement(Decimal('3'), True, '%')])
        self.assertEqual(scan_measurements('$3 million'), [Measurement(Decimal('3'), False, 'USD', 1_000_000)])
        self.assertEqual(scan_measurements('0.428이며'), [Measurement(Decimal('0.428'))])
        self.assertEqual(scan_measurements('0.0041 대비 0.0085였다.'),
                         [Measurement(Decimal('0.0041')), Measurement(Decimal('0.0085'))])

    def test_unresolved_range_sign_and_compound_unit_require_review(self):
        for phrase in ('측정 범위 3-5%', '측정 오차 ±3%', '무게 3 glorp', '속도 3 m/s', '토크 3 kg·m'):
            with self.subTest(phrase=phrase):
                with self.assertRaises(ValueError):
                    scan_measurements(phrase)
        with self.assertRaisesRegex(ValueError, '하이픈'):
            scan_measurements('3-5%', end=1)
        self.assertEqual(scan_measurements('P95-3%', start=4), [])
        self.assertEqual(scan_measurements('$3 million', end=2), [])
        self.assertEqual(scan_measurements('300 ms로'), [Measurement(Decimal('300'), False, 'ms')])

    def test_mcp_tool_listing_describes_the_actual_web_opt_in(self):
        async def inspect_tools():
            transport = StdioTransport(command=sys.executable, args=[str(ROOT / 'src/mcp_server.py')],
                                       cwd=str(ROOT), env={'FASTMCP_CHECK_FOR_UPDATES': 'off'})
            async with Client(transport) as client:
                return {tool.name: tool for tool in await client.list_tools()}

        tools = asyncio.run(inspect_tools())
        begin = tools['begin_library_research']
        review = tools['review_library_research']
        self.assertIs(begin.input_schema['properties']['allow_web']['default'], False)
        self.assertIn('기본값은 allow_web=false', begin.description)
        self.assertNotIn('기본값 true', begin.description)
        self.assertIn('별도 공개 검색어', review.description)

    def test_anthropic_http_error_uses_one_request(self):
        requests = []
        original = anthropic.Anthropic

        def respond(request):
            requests.append(request.method)
            return httpx2.Response(500, json={'error': {'message': 'mock failure'}})

        with httpx2.Client(transport=httpx2.MockTransport(respond)) as client:
            def make_client(**kwargs):
                return original(api_key='test-only', http_client=client, **kwargs)

            with patch.object(anthropic, 'Anthropic', side_effect=make_client):
                with self.assertRaises(anthropic.InternalServerError):
                    llm._anthropic({'model': 'test-judge', 'fallbacks': False}, 'test prompt')
        self.assertEqual(requests, ['POST'])

    def test_both_static_exports_include_licenses(self):
        with TemporaryDirectory() as directory:
            for name, catalog in (
                ('demo', None), ('review', ROOT / 'data/review-catalog.json'),
            ):
                output = Path(directory) / name
                export_portable(output, catalog)
                for notice in ('LICENSE', 'LICENSE_SCOPE.md', 'LICENSE-CATALOG.md'):
                    self.assertEqual((output / notice).read_bytes(), (ROOT / notice).read_bytes())
                for notice in ('LICENSE', 'LICENSE_SCOPE.md'):
                    self.assertIn(f'href="./{notice}"', (output / 'index.html').read_text())
                self.assertIn('LICENSE-CATALOG.md', (output / 'LICENSE_SCOPE.md').read_text())
                self.assertIn('연결된 출처', (output / 'guide.html').read_text())


if __name__ == '__main__':
    unittest.main()
