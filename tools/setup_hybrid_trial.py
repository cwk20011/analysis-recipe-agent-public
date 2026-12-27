"""Explicit trial model install, offline checks and replacement MCP configuration fragment."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from setup_desktop_search import config_fragment as base_config


def config_fragment(root=ROOT, cases_dir=None, model_cache=None, model_python=None):
    root = Path(root).resolve()
    fragment = base_config(root, cases_dir)
    entry = fragment['mcpServers']['analysis-recipe-library']
    entry['args'] = [str(root / 'src/desktop_trial_mcp.py')]
    entry['env'].update({
        'ANALYSIS_RECIPE_MODEL_CACHE': str(Path(model_cache or os.environ.get('ANALYSIS_RECIPE_MODEL_CACHE') or root / '.cache/search-model').resolve()),
        'ANALYSIS_RECIPE_MODEL_PYTHON': str(Path(model_python or os.environ.get('ANALYSIS_RECIPE_MODEL_PYTHON') or sys.executable).absolute()),
        'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'DO_NOT_TRACK': '1',
        'FASTMCP_CHECK_FOR_UPDATES': 'off'})
    return fragment


def download_model(model_cache):
    """Only this explicit installation action permits the public model download."""
    from desktop_trial_search import MODEL, model_identity
    from fastembed import TextEmbedding
    # The app runtime always sets offline flags; an explicitly invoked installer owns this process only.
    previous = {key: os.environ.pop(key, None) for key in ('HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE')}
    try:
        TextEmbedding(model_name=MODEL, cache_dir=str(model_cache), local_files_only=False,
                      threads=2, providers=['CPUExecutionProvider'])
        _, identity = model_identity(model_cache)
        index = ROOT / 'data/hybrid-public-index.json'
        if index.is_file():
            expected = json.loads(index.read_text(encoding='utf8'))['metadata']
            if identity != expected:
                raise ValueError('downloaded model differs from bundled public vectors; do not connect this trial')
        return {'model': MODEL, 'model_cache': str(Path(model_cache).resolve()),
                'download_requested_explicitly': True, 'query_sent': False, 'identity': identity}
    finally:
        for key, value in previous.items():
            if value is not None:
                os.environ[key] = value


async def check(root=ROOT, cases_dir=None, model_cache=None, model_python=None):
    from desktop_search import DesktopLibrary
    from desktop_trial_search import TrialLibrary
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    root = Path(root).resolve()
    library = TrialLibrary(DesktopLibrary(root), model_cache=model_cache, model_python=model_python)
    # Small public check actually loads local CPU model; absent model is an explicit error.
    compared = library.compare('실험 이상치', limit=2)
    entry = config_fragment(root, cases_dir, model_cache, model_python)['mcpServers']['analysis-recipe-library']
    transport = StdioTransport(command=entry['command'], args=entry['args'], cwd=str(root.parent),
                               env={**os.environ, **entry['env']})
    async with Client(transport) as client:
        names = {tool.name for tool in await client.list_tools()}
        expected = {'begin_library_research', 'review_library_research', 'render_research_answer',
                    'check_research_answer', 'get_library_item', 'list_question_types', 'get_library_info',
                    'save_analysis_case', 'get_analysis_case', 'search_analysis_cases', 'compare_library_search'}
        if names != expected:
            raise ValueError('trial must expose exactly ten standard tools plus compare_library_search')
        prompts = {prompt.name for prompt in await client.list_prompts()}
        if 'analysis_recipe_workflow' not in prompts:
            raise ValueError('trial workflow prompt missing')
        prompt = await client.get_prompt('analysis_recipe_workflow', {})
        if '하이브리드 시험본' not in str(prompt):
            raise ValueError('trial workflow prompt did not identify trial')
        started = await client.call_tool('begin_library_research', {'question': '공개 실험 이상치', 'allow_web': True})
        payload = started.structured_content
        if started.is_error or payload.get('allow_web') is not False:
            raise ValueError('trial external-web prohibition failed')
        if payload.get('partial_research', {}).get('unreviewed_ids'):
            review_status = review_check_status(payload)
        else:
            reviewed = await client.call_tool('review_library_research', {
                'search_id': payload['search_id'], 'recipe_ids': [], 'reference_ids': [],
                'sufficient': False, 'reason': '설치 점검: 외부 웹 금지 확인'})
            if reviewed.is_error:
                raise ValueError('trial external-web review check failed')
            review_status = review_check_status(reviewed.structured_content)
        return {**library.info, 'mcp': 'ok', 'tools': sorted(names), 'local_cpu': 'ok',
                'bm25_comparison': compared['comparison_scope'], 'file_hashes': 'ok',
                'workflow_review_check': review_status,
                'company_app_validation': 'not_performed'}


def review_check_status(response):
    if response.get('partial_research', {}).get('status') == 'error':
        raise ValueError('trial partial search failed; not an installation success or library gap')
    if response.get('web', {}).get('status') == 'disabled_by_request':
        return 'external_web_disabled'
    if response.get('next_step') == 'review_library_research' and response.get('partial_research', {}).get('unreviewed_ids'):
        # Installation is not a relevance review: preserve null templates and stop.
        return 'pending_partial_review_preserved'
    raise ValueError('trial external-web review check failed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--print-config', action='store_true')
    group.add_argument('--check', action='store_true')
    group.add_argument('--download-model', action='store_true', help='Explicit public model download; installation only, never sends questions')
    parser.add_argument('--cases-dir', type=Path)
    parser.add_argument('--model-cache', type=Path, default=ROOT / '.cache/search-model')
    parser.add_argument('--model-python', type=Path)
    args = parser.parse_args()
    if args.download_model:
        result = download_model(args.model_cache)
    elif args.print_config:
        result = config_fragment(cases_dir=args.cases_dir, model_cache=args.model_cache, model_python=args.model_python)
    else:
        result = asyncio.run(check(cases_dir=args.cases_dir, model_cache=args.model_cache, model_python=args.model_python))
    print(json.dumps(result, ensure_ascii=False, indent=2))
