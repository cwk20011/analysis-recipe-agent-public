"""승인 자료의 고정 스냅샷을 기존 BM25로 검색한다. 네트워크·파일 쓰기는 없다."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import os
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DEMO_KIND = 'public_demo_search'
REVIEW_CATALOG_PATH = 'data/review-catalog.json'
REVIEW_CATALOG_KIND = 'curated_source_summaries'
REVIEW_CATALOG_ENV = 'ANALYSIS_RECIPE_REVIEW_CATALOG'
PUBLIC_DEMO_SOURCES = {
    'http://127.0.0.1:18765/demo/experiment-allocation.html',
    'http://127.0.0.1:18765/demo/tracking-integrity.html',
}


def validate_catalog(catalog, *, public_demo=False, public_review=False):
    if not isinstance(catalog, dict) or catalog.get('_errors'):
        raise ValueError('승인 정본을 정상적으로 읽지 못했습니다.')
    if public_review and (public_demo or catalog.get('catalog_kind') != REVIEW_CATALOG_KIND):
        raise ValueError('검토 카탈로그 형식이 다릅니다.')
    seen = set()
    for kind in ('recipes', 'references'):
        if not isinstance(catalog.get(kind), list):
            raise ValueError('자료 종류별 목록이 필요합니다.')
        for row in catalog[kind]:
            if not isinstance(row, dict):
                raise ValueError('자료 형식이 다릅니다.')
            post_id = row.get('id', '')
            if not isinstance(post_id, str) or not re.fullmatch('[0-9a-f]{12}', post_id) or post_id in seen:
                raise ValueError('자료 ID가 유효하지 않거나 중복됐습니다.')
            seen.add(post_id)
            url = urlsplit(row.get('source_url', ''))
            if public_demo:
                if row.get('data_origin') != 'synthetic_demo' or row.get('source_url') not in PUBLIC_DEMO_SOURCES:
                    raise ValueError('공개 예제에는 묶음에 포함된 합성 자료 출처가 필요합니다.')
            elif url.scheme != 'https' or not url.hostname or url.username or url.password:
                raise ValueError('공개 원문 HTTPS 주소가 필요합니다.')
            if not row.get('title') or not row.get('question_types'):
                raise ValueError('제목과 질문 유형이 필요합니다.')
            if public_review:
                if row.get('data_origin') != 'curated_source_summary' or url.query or url.fragment:
                    raise ValueError('검토 자료에는 정리한 요약과 원문 주소가 필요합니다.')
                if kind == 'references' and row.get('category') != '방법론 참고자료':
                    raise ValueError('방법론 참고자료 분류가 필요합니다.')
            elif kind == 'references' and not public_demo and (row.get('review_status') != '사용자 승인'
                    or row.get('category') != '방법론 참고자료'):
                raise ValueError('미승인 참고자료는 검색 묶음에 넣지 않습니다.')


class DesktopLibrary:
    def __init__(self, root=ROOT, *, review_catalog=False):
        self.root = Path(root).resolve()
        manifest_bytes = (self.root / 'bundle-manifest.json').read_bytes()
        manifest = json.loads(manifest_bytes)
        public_demo = manifest.get('bundle_kind') == PUBLIC_DEMO_KIND
        if manifest.get('bundle_kind') not in ('private_desktop_search', PUBLIC_DEMO_KIND) or not manifest.get('files'):
            raise ValueError('검색 묶음의 검증 기록이 없습니다.')
        for name, expected in manifest['files'].items():
            relative = PurePosixPath(name)
            target = (self.root / name).resolve()
            if (relative.is_absolute() or '..' in relative.parts or '\\' in name
                    or not target.is_relative_to(self.root)):
                raise ValueError('묶음 밖의 파일 경로입니다.')
            if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
                raise ValueError(f'검색 묶음의 파일이 변경됐습니다: {name}')
        for required in ('data/catalog.json', 'web/search_core.js', 'config/question_types.yaml'):
            if required not in manifest['files']:
                raise ValueError('필수 검색 파일의 검증 기록이 없습니다.')
        catalog_path = REVIEW_CATALOG_PATH if review_catalog else 'data/catalog.json'
        if review_catalog and (not public_demo or catalog_path not in manifest['files']):
            raise ValueError('검증된 검토 카탈로그를 찾지 못했습니다.')
        self.catalog = json.loads((self.root / catalog_path).read_text(encoding='utf-8'))
        validate_catalog(self.catalog, public_demo=public_demo and not review_catalog, public_review=review_catalog)
        self.counts = {k: len(self.catalog[k]) for k in ('recipes', 'references')}
        if self.counts != manifest.get('review_counts' if review_catalog else 'counts'):
            raise ValueError('검증 기록의 자료 수가 다릅니다.')
        data = yaml.safe_load((self.root / 'config/question_types.yaml').read_text(encoding='utf-8'))
        self.types = {x['id']: x for axis in ('analyst', 'data_scientist') for x in data[axis]}
        if any(code not in self.types for kind in self.counts for row in self.catalog[kind] for code in row['question_types']):
            raise ValueError('정의되지 않은 질문 유형입니다.')
        self.info = {'bundle_kind': manifest['bundle_kind'], 'created_at': manifest['created_at'],
            'snapshot_sha256': manifest['files'][catalog_path], 'counts': self.counts,
            'allow_web': False, 'update_mode': 'manual_snapshot'}
        self.node = os.environ.get('ANALYSIS_RECIPE_NODE') or shutil.which('node')
        if not self.node:
            raise ValueError('Node.js 실행 파일을 찾지 못했습니다. 자료 부재가 아닙니다.')

    def search(self, question, question_types=None, limit=5):
        if not isinstance(question, str) or not question.strip():
            raise ValueError('분석 주제어를 입력하세요.')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
            raise ValueError('검색 수는 1~5 사이여야 합니다.')
        codes = question_types or re.findall(r'\b[AD]\d{2}\b', question, re.I)
        if not isinstance(codes, list) or any(not isinstance(code, str) for code in codes):
            raise ValueError('질문 유형 목록이 필요합니다.')
        codes = [x.upper() for x in codes]
        if set(codes) - self.types.keys():
            raise ValueError('알 수 없는 질문 유형입니다.')
        payload = {'catalog': self.catalog, 'question': question.strip(), 'question_types': codes, 'limit': limit}
        result = subprocess.run([self.node, str(self.root / 'web/search_core.js')],
            input=json.dumps(payload, ensure_ascii=False), encoding='utf-8', text=True,
            capture_output=True, check=True, timeout=20)
        response = json.loads(result.stdout)
        if response['next_step'] == 'consider_web_search':
            response['next_step'] = 'report_library_gap'
        return response

    def get_item(self, item_id):
        return next((deepcopy(row) for kind in self.counts for row in self.catalog[kind] if row['id'] == item_id), None)

    def list_types(self):
        return [{'id': code, 'name': row['name'], 'description': row.get('desc', ''),
                 **{kind: sum(code in x['question_types'] for x in self.catalog[kind]) for kind in self.counts}}
                for code, row in self.types.items()]
