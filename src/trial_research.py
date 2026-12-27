"""Experimental aspect discovery; production discover and ranking stay unchanged."""
from copy import deepcopy
import re

from partial_research import discover, KINDS, REVIEW_EXCLUSION_CODES
from research_flow import ResearchFlow
from retrieval_experiment import explicit_match
from desktop_trial_search import (ALLOCATION_ASPECT, allocation_validation_match, price_renewal_intent,
                                  price_renewal_supported, randomized_source_requested, randomized_source_supported)
from practical_search_intent import ASPECTS, has_independent_aspects, practical_evidence
from search_constraints import aspect_evidence_exclusion

MAX_SEARCHES = 5


def aspect_queries(original, question):
    """Use explicit separators, not arbitrary token pairs, for distinct aspects."""
    parts = re.split(r'[,;·\n]+', question)
    queries = [p.strip() for p in parts] if len(parts) > 1 else []
    queries += [r.get('query') for r in original.get('query_suggestions', [])
                if isinstance(r, dict) and r.get('scope') == 'partial_question']
    result = []
    seen = {question.strip().casefold()}
    for query in queries:
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
            continue
        query = query.strip()
        if query.casefold() in seen:
            continue
        result.append(query)
        seen.add(query.casefold())
        if len(result) == MAX_SEARCHES:
            break
    return result


def partial_candidate_matches(record, question, types):
    if record.get('candidate_match') == 'allocation_lexical':
        return allocation_validation_match(record, question, types)
    if randomized_source_requested(question) and not randomized_source_supported(record):
        return False
    return explicit_match(record, question, types)


def discover_trial(search, original, question, question_types, limit, when_rejected=False):
    state = {'status': 'not_needed', 'searches': [], 'candidates': {k: [] for k in KINDS}}
    sources = original.get('sources', {})
    additional = original.get('additional_review_candidates', {})
    aspect_candidates = original.get('aspect_review_candidates', {})
    searched_aspects = [label for label, *_ in ASPECTS if label in original.get('searched_aspects', ())]
    trace_groups = [(label, 'ok', {kind: {row['id'] for row in aspect_candidates.get(kind, [])
                                         if any(hit['aspect'] == label for hit in row['aspect_matches'])}
                                   for kind in KINDS}) for label in searched_aspects]
    criteria = original.get('candidate_review', {})
    if criteria.get('allocation_ratio_check'):
        trace_groups.append((ALLOCATION_ASPECT, 'ok', {
            kind: {row['id'] for row in additional.get(kind, []) if row.get('candidate_match') == 'allocation_lexical'}
            for kind in KINDS}))
    needs_price_evidence = criteria.get('require_price_renewal_evidence', False)
    requested_intents = criteria.get('practical_intents', []) if criteria.get('restrict_practical_purpose') else []
    has_additional = any(additional.values())
    # If review is already needed, discover the other aspects before presenting the review form.
    should_search_aspects = when_rejected or has_additional
    if not all(sources.get(k, {}).get('status') == 'ok' for k in KINDS):
        return state
    queries = (aspect_queries(original, question) if should_search_aspects or
               not any(sources[k]['data']['results'] for k in KINDS) else [])
    if not queries and not has_additional and not trace_groups and not any(aspect_candidates.values()):
        return state
    if queries or has_additional or any(aspect_candidates.values()):
        state['status'] = 'ok'
    pools = {k: [] for k in KINDS}
    lookup = {k: {} for k in KINDS}
    exclusions = {}

    def exclude(code, rid):
        exclusions.setdefault(code, []).append(rid)

    def search_aspect(query, types, count):
        response = search(query, types, count)
        extra = response.get('additional_review_candidates', {})
        if any(extra.values()):
            response = deepcopy(response)
            for kind in KINDS:
                group = response['sources'][kind]
                if group['status'] == 'ok':
                    group['data']['results'] = (group['data']['results'] + extra[kind])[:count]
        return response

    for index, query in enumerate(queries, 1):
        one = deepcopy(original)
        one['query_suggestions'] = [{'query': query, 'scope': 'partial_question'}]
        discovered = discover(search_aspect, one, question, question_types, limit, should_search_aspects)
        state['searches'].extend(discovered['searches'])
        if discovered['status'] == 'error':
            state['status'] = 'error'
        trace_groups.append((f'subquery_{index}', discovered['status'],
                             {kind: {row['id'] for row in discovered['candidates'][kind]} for kind in KINDS}))
        for kind in KINDS:
            rows = []
            for record in discovered['candidates'][kind]:
                # Splitting may simplify a topic, but cannot remove a named method/type.
                if not partial_candidate_matches(record, question, question_types):
                    exclude('explicit_method_or_type_mismatch', record['id'])
                    continue
                if needs_price_evidence and not price_renewal_supported(record):
                    exclude('price_renewal_relationship_missing', record['id'])
                    continue
                if requested_intents and not practical_evidence(record, requested_intents):
                    exclude('practical_purpose_mismatch', record['id'])
                    continue
                rid = record['id']
                if rid not in lookup[kind]:
                    lookup[kind][rid] = deepcopy(record)
                else:
                    existing = lookup[kind][rid]
                    existing['matched_queries'] = list(dict.fromkeys(
                        existing['matched_queries'] + record['matched_queries']))
                rows.append(rid)
            pools[kind].append(rows)
    for kind in KINDS:
        original_ids = {row['id'] for row in sources[kind].get('data', {}).get('results', [])}
        additional_ids = []
        for row in additional.get(kind, []):
            rid = row['id']
            if rid in original_ids:
                continue
            if not partial_candidate_matches(row, question, question_types):
                exclude('explicit_method_or_type_mismatch', rid)
                continue
            if rid not in lookup[kind] or row.get('candidate_match') in {'allocation_lexical', 'practical_intent'}:
                lookup[kind][rid] = dict(deepcopy(row), coverage_scope='partial_question',
                    matched_queries=[question], subquery_match=deepcopy(row.get('search_match', {})),
                    search_match={'kind': 'partial', 'label': '하이브리드 추가 검토 후보',
                                  'evidence_scope': 'partial_question_not_full_coverage'})
            additional_ids.append(rid)
        if additional_ids:
            if any(lookup[kind][rid].get('candidate_match') in {'allocation_lexical', 'practical_intent'}
                   for rid in additional_ids):
                pools[kind].insert(0, additional_ids)
            else:
                pools[kind].append(additional_ids)
        facet_pools = []
        for row in aspect_candidates.get(kind, []):
            rid = row['id']
            if rid in original_ids:
                continue
            lookup[kind][rid] = dict(deepcopy(row), coverage_scope='partial_question',
                matched_queries=[match['aspect'] for match in row['aspect_matches']])
            facet_pools.append([rid])
        pools[kind] = facet_pools + pools[kind]
        selected = []
        # Every aspect gets a first opportunity before any gets a second.
        for rank in range(2):
            for rows in pools[kind]:
                if rank >= len(rows) or rows[rank] in selected:
                    continue
                selected.append(rows[rank])
                if len(selected) == min(limit, 3):
                    break
            if len(selected) == min(limit, 3):
                break
        state['candidates'][kind] = [lookup[kind][rid] for rid in selected]
    state['allocation'] = 'round_robin_aspect_first_with_existing_limits'
    shown = {kind: {row['id'] for row in state['candidates'][kind]} for kind in KINDS}
    capped = sorted({rid for kind in KINDS for rid in lookup[kind] if rid not in shown[kind]})
    if capped:
        exclusions['partial_candidate_limit'] = capped
    state['trace_aspects'] = [
        {'aspect': label, 'status': status, 'candidates': {kind: len(ids[kind]) for kind in KINDS},
         'shown': {kind: len(ids[kind] & shown[kind]) for kind in KINDS}}
        for label, status, ids in trace_groups]
    state['trace_exclusions'] = exclusions
    return state


class TrialResearchFlow(ResearchFlow):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('discoverer', discover_trial)
        super().__init__(*args, **kwargs)

    def _aspect_exclusion(self, record, question, question_types, query):
        if not partial_candidate_matches(record, question, question_types):
            return 'explicit_method_or_type_mismatch'
        if price_renewal_intent(question) and not has_independent_aspects(question) and not price_renewal_supported(record):
            return 'price_renewal_relationship_missing'
        return aspect_evidence_exclusion(record, query)

    @staticmethod
    def _with_template(response):
        if 'search' in response:
            response['search'].pop('additional_review_candidates', None)
            response['search'].pop('aspect_review_candidates', None)
        partial = response.get('partial_research', {})
        pending = set(partial.get('unreviewed_ids', []))
        response['partial_review_template'] = [
            {'id': row['id'], 'relevant': None, 'reason': '', 'contribution': '', 'not_covered': ''}
            for rows in partial.get('candidates', {}).values() for row in rows if row['id'] in pending]
        response['trial_review_guidance'] = (
            '양식의 null은 미판정이다. 각 후보를 읽고 relevant와 이유를 직접 채운다. '
            '관련 후보의 contribution·not_covered를 채우면 자동 선택된다. 이전 선택과 검토는 이어받는다. 미판정 제출은 거부된다. '
            '최종 검사는 관련 문단만이 아니라 실제 전달할 전체 문장을 제출하고 반환문을 그대로 사용한다. '
            '검사는 제출 문장만 확인하며 앱이 실제 보낸 최종 출력은 감시하지 않는다. '
            '제외 후보에는 선택적으로 reason_code를 넣는다.')
        if pending:
            response['partial_exclusion_reason_codes'] = list(REVIEW_EXCLUSION_CODES)
        return response

    def begin(self, *args, **kwargs):
        return self._with_template(super().begin(*args, **kwargs))

    async def review(self, *args, **kwargs):
        return self._with_template(await super().review(*args, **kwargs))
