"""웹과 에이전트가 동일한 무료 BM25·주제어 검색 코드를 사용한다."""
from __future__ import annotations
import json
import os
import subprocess
from pathlib import Path
from recipe_search import QUESTION_CODE_RE, load_question_types, load_records
from reference_search import load_references

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / 'web' / 'search_core.js'

def public_demo_catalog():
    manifest_path = ROOT / 'bundle-manifest.json'
    if os.environ.get('ANALYSIS_RECIPE_DISABLE_DEMO') == '1' or not manifest_path.is_file():
        return None
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('bundle_kind') != 'public_demo_search':
        return None
    from desktop_search import DesktopLibrary, REVIEW_CATALOG_ENV
    return DesktopLibrary(ROOT, review_catalog=os.environ.get(REVIEW_CATALOG_ENV) == '1').catalog


def load_catalog():
    demo_catalog = public_demo_catalog()
    if demo_catalog is not None:
        return demo_catalog
    result = {'recipes': [], 'references': [], '_errors': {}}
    try:
        result['recipes'] = load_records()
    except Exception:
        result['_errors']['recipes'] = True
    try:
        result['references'] = load_references()
    except Exception:
        result['_errors']['references'] = True
    return result

def search_library(question, question_types=None, limit=3):
    query = question.strip()
    if not query:
        raise ValueError('분석 질문을 입력해야 합니다')
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
        raise ValueError('limit은 1부터 5 사이의 정수여야 합니다')
    codes = [x.upper() for x in (question_types or QUESTION_CODE_RE.findall(query))]
    invalid = sorted(set(codes) - set(load_question_types()))
    if invalid:
        raise ValueError('알 수 없는 질문 유형 코드: ' + ', '.join(invalid))
    try:
        request = {'catalog': load_catalog(), 'question': query, 'question_types': codes, 'limit': limit}
        response = subprocess.run(['node', str(CORE)], input=json.dumps(request, ensure_ascii=False),
                                  encoding='utf-8', text=True, capture_output=True, check=True, timeout=20)
        return json.loads(response.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        error = {'status': 'error', 'message': '검색을 실행하지 못했습니다. 자료가 없다는 뜻이 아닙니다.'}
        return {'question': query, 'sources': {'recipes': dict(error), 'references': dict(error)},
                'next_step': 'resolve_search_error', 'notice': '공통 검색을 실행하지 못했습니다.'}
