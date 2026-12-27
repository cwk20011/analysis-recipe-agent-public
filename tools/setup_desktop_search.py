"""검색 묶음 확인 및 Claude 설정 조각 출력. 기존 앱 설정을 쓰거나 덮어쓰지 않는다."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def config_fragment(root=ROOT, cases_dir=None, *, review_catalog=False):
    from desktop_search import REVIEW_CATALOG_ENV
    root = Path(root).resolve()
    node = shutil.which('node')
    if not node:
        raise ValueError('Node.js를 설치한 뒤 터미널을 다시 열어 주세요.')
    result = {'mcpServers': {'analysis-recipe-library': {
        # Resolving a POSIX venv symlink selects the global interpreter,
        # which may not have the dependencies installed in this environment.
        'command': str(Path(sys.executable).absolute()),
        'args': [str(root / 'src/desktop_mcp.py')],
        'env': {'PYTHONUTF8': '1', 'ANALYSIS_RECIPE_NODE': str(Path(node).resolve())}}}}
    result['mcpServers']['analysis-recipe-library']['env'][REVIEW_CATALOG_ENV] = '1' if review_catalog else '0'
    directory = cases_dir or os.environ.get('ANALYSIS_RECIPE_CASES_DIR')
    if directory:
        from analysis_cases import validate_store_directory
        result['mcpServers']['analysis-recipe-library']['env']['ANALYSIS_RECIPE_CASES_DIR'] = str(validate_store_directory(directory, root))
    return result


async def check(root=ROOT, cases_dir=None, *, review_catalog=False):
    from desktop_search import DesktopLibrary
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    library = DesktopLibrary(root, review_catalog=review_catalog)
    config = config_fragment(root, cases_dir, review_catalog=review_catalog)['mcpServers']['analysis-recipe-library']
    enabled = 'ANALYSIS_RECIPE_CASES_DIR' in config['env']
    if enabled:
        import sqlite3
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE VIRTUAL TABLE check_fts USING fts5(text)')
    transport = StdioTransport(command=config['command'], args=config['args'],
        cwd=str(Path(root).parent), env={**os.environ, **config['env']})
    async with Client(transport) as client:
        tools = {x.name for x in await client.list_tools()}
        expected = {'begin_library_research', 'review_library_research', 'render_research_answer',
                    'check_research_answer', 'get_library_item', 'list_question_types', 'get_library_info',
                    'save_analysis_case', 'get_analysis_case', 'search_analysis_cases'}
        if tools != expected:
            raise ValueError('검색 도구 목록이 다릅니다.')
        if 'analysis_recipe_workflow' not in {p.name for p in await client.list_prompts()}:
            raise ValueError('답변 검사 지침 프롬프트를 찾지 못했습니다.')
        result = await client.call_tool('get_library_info', {})
        info = result.structured_content
        if (result.is_error or {k: info.get(k) for k in library.info} != library.info
                or info.get('analysis_cases', {}).get('enabled') is not enabled):
            raise ValueError('자료 버전 확인에 실패했습니다.')
        started = (await client.call_tool('begin_library_research',
            {'question': '실험 이상치', 'allow_web': True})).structured_content
        if started.get('allow_web') is not False:
            raise ValueError('저장 자료 전용 정책 확인에 실패했습니다.')
        reviewed = (await client.call_tool('review_library_research', {
            'search_id': started['search_id'], 'recipe_ids': [], 'reference_ids': [],
            'sufficient': False, 'reason': '설치 점검: 웹 검색 금지 확인'})).structured_content
        if reviewed['web']['status'] != 'disabled_by_request':
            raise ValueError('웹 검색 금지 확인에 실패했습니다.')
        return {**info, 'mcp': 'ok', 'file_hashes': 'ok', 'tools': sorted(tools),
                'cases_fts5': 'ok' if enabled else 'not_requested'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--print-config', action='store_true')
    group.add_argument('--check', action='store_true')
    parser.add_argument('--cases-dir', type=Path, help='회사 승인 로컬 폴더. 지정하지 않으면 사내 저장은 비활성')
    parser.add_argument('--review-catalog', action='store_true', help='동봉한 공개 검토용 요약으로 검색합니다.')
    args = parser.parse_args()
    options = {'cases_dir': args.cases_dir, 'review_catalog': args.review_catalog}
    result = config_fragment(**options) if args.print_config else asyncio.run(check(**options))
    print(json.dumps(result, ensure_ascii=False, indent=2))
