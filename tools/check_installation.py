"""배포본을 외부 검색과 유료 모델 호출 없이 점검한다."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from urllib.parse import urlencode, urlsplit
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
DEMO_RECIPE_ID = 'd3a000000001'
DEMO_REFERENCE_ID = 'd3a000000002'
DEMO_QUESTION = '실험 배정 비율 불일치와 이벤트 누락 구분'
DEMO_SOURCE = 'http://127.0.0.1:18765/demo/experiment-allocation.html'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check_files():
    from settings import PUBLIC_RELEASE_KIND, load_public_consensus_judges

    manifest = json.loads((ROOT / 'release-manifest.json').read_text(encoding='utf-8'))
    for name, digest in manifest['files'].items():
        target = (ROOT / name).resolve()
        require(target.is_relative_to(ROOT.resolve()), '묶음 밖의 파일 경로입니다.')
        require(hashlib.sha256(target.read_bytes()).hexdigest() == digest, f'배포 파일이 변경됐습니다: {name}')
    if manifest.get('bundle_kind') == PUBLIC_RELEASE_KIND:
        import llm
        load_public_consensus_judges(ROOT, set(llm.PROVIDERS), allow_unconfigured=True)
    return manifest


def check_http(demo=False):
    from web_app import Handler, ThreadingHTTPServer
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def request(path, payload=None):
        req = urllib.request.Request(base + path, None if payload is None else json.dumps(payload).encode(),
                                     {'Content-Type': 'application/json'})
        with opener.open(req, timeout=15) as response:
            return json.load(response)
    try:
        catalog = request('/api/catalog')
        ids = [DEMO_RECIPE_ID] if demo else []
        if demo:
            for kind, question, item_id in (
                ('recipes', DEMO_QUESTION, DEMO_RECIPE_ID),
                ('references', '로그 정합성 이벤트 계약', DEMO_REFERENCE_ID),
            ):
                result = request('/api/search?' + urlencode({'q': question}))
                items = result['sources'][kind]['data']['results']
                source = next((row['source_url'] for row in items if row['id'] == item_id), None)
                require(source, f'HTTP 검색에서 {kind} 예제를 확인하지 못했습니다.')
                with opener.open(base + urlsplit(source).path, timeout=15) as original:
                    require('합성 예제' in original.read().decode('utf-8'), 'HTTP 예제 원문을 확인하지 못했습니다.')
        started = request('/api/research/start', {'question': DEMO_QUESTION if demo else '설치 점검', 'allow_web': demo})
        require(started['allow_web'] is False, 'HTTP에서 외부 검색이 비활성화되지 않았습니다.')
        reviewed = request('/api/research/review', {'search_id': started['search_id'], 'recipe_ids': ids,
            'reference_ids': [], 'sufficient': demo, 'reason': '설치 점검은 저장 자료만 사용',
            'partial_reviews': demo_reviews(started) if demo else []})
        require(reviewed['web']['status'] in ('not_needed', 'disabled_by_request'), 'HTTP에서 외부 검색이 실행됐습니다.')
        rendered = request('/api/research/render', {'search_id': started['search_id'],
            'answer': '저장 자료만 사용하는 설치 점검입니다.', 'source_ids': ids})
        if demo:
            require(DEMO_SOURCE in rendered['markdown'], 'HTTP 렌더에 예제 출처가 없습니다.')
        else:
            require(rendered['web_status'] == 'disabled_by_request', 'HTTP 답변 상태가 다릅니다.')
        return {kind: len(catalog[kind]) for kind in ('recipes', 'references')}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def demo_reviews(started):
    decisions = []
    for rows in started.get('partial_research', {}).get('candidates', {}).values():
        for row in rows:
            relevant = row['id'] == DEMO_RECIPE_ID
            decision = {'id': row['id'], 'relevant': relevant,
                        'reason': '합성 예제의 배정 검증 절차' if relevant else '이 설치 점검 질문의 근거 범위 밖'}
            if relevant:
                decision.update(contribution='배정 원장과 이벤트의 비교를 설명', not_covered='실제 서비스 결과는 알 수 없음')
            decisions.append(decision)
    return decisions


async def check_mcp(demo=False, hybrid=False, model_cache=None):
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    source = 'src/desktop_trial_mcp.py' if hybrid else 'src/desktop_mcp.py' if demo else 'src/mcp_server.py'
    env = {**os.environ, 'ANALYSIS_RECIPE_LEGACY_TOOLS': '0', 'FASTMCP_CHECK_FOR_UPDATES': 'off',
           'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1'}
    env.pop('ANALYSIS_RECIPE_CASES_DIR', None)
    env.pop('ANALYSIS_RECIPE_DISABLE_DEMO', None)
    if model_cache is not None:
        env['ANALYSIS_RECIPE_MODEL_CACHE'] = str(model_cache.resolve())
    transport = StdioTransport(command=sys.executable, args=[source], cwd=str(ROOT), env=env)
    async with Client(transport) as client:
        names = {tool.name for tool in await client.list_tools()}
        basic = {'begin_library_research', 'review_library_research', 'render_research_answer'}
        if demo:
            basic.update({'get_library_item', 'get_library_info', 'check_research_answer'})
            require(basic <= names and ('compare_library_search' in names) == hybrid, 'MCP 예제 도구 목록이 다릅니다.')
        else:
            require(names == basic | {'get_recipe', 'list_question_types'}, 'MCP 기본 도구 목록이 다릅니다.')
        if hybrid:
            compared = (await client.call_tool('compare_library_search', {'question': DEMO_QUESTION})).structured_content
            require(compared['provider'] == 'CPUExecutionProvider' and compared['external_network'] is False
                    and compared['paid_api_calls'] == 0 and compared['hybrid']['search_mode'] == 'local_cpu_hybrid_trial',
                    'MCP에서 오프라인 CPU 검색을 실행하지 못했습니다.')
        started = (await client.call_tool('begin_library_research',
            {'question': DEMO_QUESTION if demo else '설치 점검', 'allow_web': demo})).structured_content
        require(started['allow_web'] is False, 'MCP 웹 정책이 전달되지 않았습니다.')
        ids = [DEMO_RECIPE_ID] if demo else []
        reviewed = (await client.call_tool('review_library_research', {'search_id': started['search_id'],
            'recipe_ids': ids, 'reference_ids': [], 'sufficient': demo,
            'reason': '설치 점검은 저장 자료만 사용',
            'partial_reviews': demo_reviews(started) if demo else []})).structured_content
        require(reviewed['web']['status'] in ('not_needed', 'disabled_by_request'), 'MCP에서 외부 검색이 실행됐습니다.')
        rendered = (await client.call_tool('render_research_answer', {'search_id': started['search_id'],
            'answer': '저장 자료만 사용하는 설치 점검입니다.', 'source_ids': ids})).structured_content
        if demo:
            checked = (await client.call_tool('check_research_answer', {
                'search_id': started['search_id'], 'answer': rendered['markdown'],
                'render_contract_digest': rendered['provenance_contract']['digest']})).structured_content
            require(checked['status'] == 'passed' and DEMO_SOURCE in checked['markdown'], 'MCP 최종 답변의 출처를 확인하지 못했습니다.')
        else:
            require(rendered['web_status'] == 'disabled_by_request', 'MCP 답변 상태가 다릅니다.')


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hybrid', action='store_true', help='동봉 예제와 설치한 로컬 CPU 모델을 사용합니다.')
    parser.add_argument('--model-cache', type=Path)
    args = parser.parse_args()
    require(sys.version_info >= (3, 11), 'Python 3.11 이상이 필요합니다.')
    manifest = check_files()
    demo = manifest.get('bundle_kind') == 'open_source_demo_candidate'
    require(demo or not args.hybrid, '하이브리드 점검에는 공개 예제 묶음이 필요합니다.')
    node = subprocess.run(['node', '--version'], capture_output=True, text=True, check=True).stdout.strip()
    library = check_http(demo)
    asyncio.run(check_mcp(demo, args.hybrid, args.model_cache))
    print(json.dumps({'python': sys.version.split()[0], 'node': node, 'library': library,
        'http': 'ok', 'mcp': 'ok', 'web_status': 'disabled_by_request',
        'demo_source': 'verified' if demo else 'not_included', 'hybrid': args.hybrid}))


if __name__ == '__main__':
    main()
