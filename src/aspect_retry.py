"""Bounded local searches for evidence gaps proposed by the calling model."""
from copy import deepcopy
from html import unescape
from itertools import zip_longest
import re

from typing_extensions import TypedDict

from partial_research import KINDS


class RetryAspect(TypedDict):
    gap: str
    query: str
    why: str


def query_key(text):
    return ' '.join(text.casefold().split())


def validate_aspects(values, used_queries):
    if not isinstance(values, list) or not 1 <= len(values) <= 3:
        raise ValueError('retry_aspects는 1~3개의 검증 관점이어야 합니다')
    aspects = []
    used = set(used_queries)
    for value in values:
        if not isinstance(value, dict) or set(value) != {'gap', 'query', 'why'}:
            raise ValueError('각 검증 관점에 gap·query·why를 입력하세요')
        clean = {}
        for field, limit in (('gap', 120), ('query', 180), ('why', 240)):
            raw = value[field]
            if not isinstance(raw, str) or not 1 <= len(raw.strip()) <= limit:
                raise ValueError(f'{field}는 1~{limit}자의 공개 주제 문구로 입력하세요')
            if re.search(r'\w+://|\bwww\.', unescape(raw), re.I):
                raise ValueError('검증 관점에는 웹 주소 없이 공개 주제어만 넣으세요')
            clean[field] = ' '.join(raw.split())
        key = query_key(clean['query'])
        if key in used:
            raise ValueError('이미 실행했거나 같은 요청에 중복된 검색어입니다. 빈 검증 관점에 맞게 바꾸세요')
        used.add(key)
        aspects.append(clean)
    return aspects


def search_aspects(search, aspects, types, limit, covered, previously_excluded, exclude_candidate):
    cap = min(limit, 3)
    state = {'status': 'ok', 'searches': [], 'candidates': {kind: [] for kind in KINDS},
             'trace_aspects': [], 'trace_exclusions': {}, 'origin': 'calling_model'}
    pools = {kind: [] for kind in KINDS}
    records = {kind: {} for kind in KINDS}
    for index, aspect in enumerate(aspects, 1):
        query = aspect['query']
        label = f'llm_aspect_{index}'
        try:
            result = search(query, types, cap)
            sources = result['sources']
            if any(sources.get(kind, {}).get('status') != 'ok' for kind in KINDS):
                raise ValueError('local retrieval failed')
        except Exception:
            state['status'] = 'error'
            state['searches'].append(dict(aspect, aspect_id=label, status='error'))
            state['trace_aspects'].append({'aspect': label, 'origin': 'calling_model', 'status': 'error',
                                           'candidates': dict.fromkeys(KINDS, 0), 'shown': dict.fromkeys(KINDS, 0)})
            continue
        state['searches'].append(dict(aspect, aspect_id=label, status='ok'))
        counts = {}
        for kind in KINDS:
            retrieved = sources[kind]['data']['results'] + result.get('additional_review_candidates', {}).get(kind, [])
            retrieved += result.get('aspect_review_candidates', {}).get(kind, [])
            pool = []
            counts[kind] = len({row['id'] for row in retrieved})
            for row in retrieved:
                rid = row['id']
                if rid in covered or rid in pool:
                    continue
                if rid in previously_excluded:
                    state['trace_exclusions'].setdefault('previously_reviewed_excluded', []).append(rid)
                    continue
                exclusion = exclude_candidate(row, query)
                if exclusion:
                    state['trace_exclusions'].setdefault(exclusion, []).append(rid)
                    continue
                if rid not in records[kind]:
                    records[kind][rid] = dict(deepcopy(row), candidate_origin='calling_model',
                        coverage_scope='partial_question', matched_queries=[],
                        subquery_match=deepcopy(row.get('search_match', {})), search_match={
                            'kind': 'partial', 'label': '호출 모델이 제안한 검증 관점',
                            'evidence_scope': 'partial_question_not_full_coverage'})
                records[kind][rid]['matched_queries'].append(query)
                pool.append(rid)
            pools[kind].append(pool)
        state['trace_aspects'].append({'aspect': label, 'origin': 'calling_model', 'status': 'ok', 'candidates': counts})

    for kind in KINDS:
        interleaved = dict.fromkeys(rid for rank in zip_longest(*pools[kind]) for rid in rank if rid is not None)
        shown = list(interleaved)[:cap]
        state['candidates'][kind] = [records[kind][rid] for rid in shown]
        overflow = interleaved.keys() - set(shown)
        if overflow:
            state['trace_exclusions'].setdefault('partial_candidate_limit', []).extend(overflow)
    for trace, aspect in zip(state['trace_aspects'], state['searches']):
        trace['shown'] = {kind: sum(aspect['query'] in row['matched_queries'] for row in state['candidates'][kind])
                          for kind in KINDS}
    return state
