"""Private trial adapter. Public vectors only; questions stay in local process pipes."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

from hybrid_query_recall import recall_hybrid
from hybrid_relevance import prepare_fields, field_similarities
from hybrid_scope import question_scope
from practical_search_intent import apply_practical_intents, aspect_review_candidates, has_independent_aspects, requested_aspects
from retrieval_experiment import KINDS, chunks_for_record, dense_rank, freeze_digest, explicit_match, fields_for_record
from source_design import RANDOMIZED_DESIGN, randomized_source_requested, randomized_source_supported

ROOT = Path(__file__).resolve().parents[1]
MODEL = 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
TOKEN_LIMIT = 128
ADDITIONAL_REVIEW_MIN_SIMILARITY = .55
EVIDENCE_MIN_SIMILARITY = .45
EVIDENCE_MIN_COVERAGE = .50
BROAD_QUERY_TERMS = frozenset('ai llm genai 분석 실험 검증 평가 모델 모형 지표 데이터 방법 않는 '
                              'analysis experiment validation evaluation model metric data method how we in to'.split())
MODEL_FILES = ('model_optimized.onnx', 'tokenizer.json', 'tokenizer_config.json', 'config.json', 'special_tokens_map.json')
IDENTITY_KEYS = ('model', 'model_files_sha256', 'model_token_limit', 'dimensions', 'provider')
TRIAL_NOTICE = ('로컬 CPU 하이브리드 시험 후보다. 관련성·충분성은 미판정이며 부분 검증 관점을 질문 전체의 근거로 격상하지 않는다. '
                '범위·한계·원문을 검토해야 한다. API0·외부 네트워크 없음은 이 검색 프로세스 범위다. 회사 Claude 서비스 처리는 별개다.')
TRIAL_INSTRUCTIONS = ('\n하이브리드 시험본: 공개 문서 벡터와 로컬 다국어 MiniLM CPU를 사용한다. '
    'compare_library_search는 같은 질문의 원래 BM25와 시험 하이브리드를 비교한다. '
    '비교에는 일반화한 공개 분석 질문 전체와 쉼표로 나눈 관점을 전달할 수 있다. 회사명·내부 필드·수치·회사 원문은 넣지 않는다. '
    '공개 주제어 2~4개는 각 재검색 관점의 간결한 표현에 적용하며 명시 방법·유형·조건을 삭제하지 않는다. '
    '질문의 현재 실험 맥락과 출처에 요구한 연구 설계를 구분한다. 예를 들어 무작위 실험 사례만 요청했다면 그 제한을 그대로 전달한다. '
    '관점별 후보의 발췌와 범위를 보고 partial_review_template을 모두 검토한다. weak_evidence 발췌는 보류 단서다. '
    '모델/색인 오류는 자료 부재가 아니다. 외부 웹 금지·최종 문장 전체 submitted_text_only 검사를 유지한다.\n')
ALIAS_PATTERNS = {
    'SRM': r'\bSRM\b|sample\s+ratio\s+mismatch|표본\s*비율\s*불일치',
    'winsorization': r'\bwinsori[sz](?:ation|e|ing)\b|윈[저져]화',
    'novelty': r'\bnovelty(?:\s+effect)?\b|신기\s*효과|신규성\s*효과',
}
LEXICAL_ALIASES = {'SRM': '표본 비율 불일치', 'winsorization': '윈저화', 'novelty': '신기 효과'}
EXPERIMENT_CONTEXT = re.compile(
    r'\ba\s*[/–-]\s*[ab]\b|실험|대조군|처리군|'
    r'\b(?:experiments?|trials?|RCTs?|randomi[sz](?:ed|ation)|(?:control|treatment) (?:arms?|groups?)|holdout)\b'
    r'|\b(?:test\s+(?:buckets?|protocols?)|variant\s+[a-z0-9]+|feature flags?)\b', re.I)
ASSIGNMENT = re.compile(r'배정|배분|할당|분배|분할|나눴|나누|\b(?:allocat\w*|assign\w*|bucket\w*|splits?)\b', re.I)
ALLOCATION_RATIO = re.compile(
    r'(?:배정|배분|할당|분배)\s*(?:비율|불균형)'
    r'|\b(?:allocation|assignment|bucket)\s+(?:ratios?|proportions?|shares?|splits?)\b', re.I)
EXPERIMENT_GROUP_RATIO = re.compile(
    r'(?:인원|표본|트래픽)\s*(?:비율|불균형)|군별\s*(?:비율|분포)'
    r'|\b(?:traffic|group|arm)\s+(?:ratios?|proportions?|shares?|splits?)\b', re.I)
GROUP_COUNTS = re.compile(
    r'(?:군별|(?:실험|대조|처리)군(?:의)?|그룹별)\s*(?:실제\s*)?(?:인원|유저\s*수|참가자\s*수|건수)'
    r'|(?:참가자|유저|사용자|방문자)\s*수.{0,16}(?:군별|그룹|대조군|처리군)'
    r'|\b(?:group|arm|bucket|variant)\s+(?:sizes?|counts?)\b'
    r'|\b(?:counts?|participants|users|visitors|traffic|signups)\b[^.!?\n]{0,28}'
    r'\b(?:per|across|between|each)\s+(?:arms?|groups?|buckets?|variants?)\b'
    r'|\b(?:(?:control|treatment)(?:\s+(?:arm|group))?|arms?|groups?|buckets?|variants?(?:\s+[a-z0-9]+)?)\b'
    r'\s+(?:got|received|had)\s+(?:(?:far|much)\s+)?(?:more|fewer|less|\d[\d,]*)\b'
    r'\s+(?:participants|viewers|users|shoppers|visitors|signups)\b', re.I)
EXPERIMENT_GROUP = r'(?:(?:test|experiment)\s+)?(?:arms?|groups?|buckets?|variants?)'
MEMBERSHIP_COUNTS = re.compile(
    rf'\b(?:enrol(?:l)?ment|assignment|participant|user|visitor)\s+(?:counts?|totals?|headcounts?)\s+'
    rf'(?:per|by|across|between)\s+{EXPERIMENT_GROUP}\b'
    rf'|\b(?:counts?|totals?|tall(?:y|ies)|headcounts?|participants|users|visitors|sign[ -]?ups)\s+'
    rf'(?:assigned|allocated|enrolled|routed)\s+(?:to|in|into|among)\s+(?:(?:the|each)\s+)?{EXPERIMENT_GROUP}\b', re.I)
PROJECTED_COUNT = re.compile(
    r'\b(?:planned|expected|required|projected|estimated|target)\s+(?:(?:enrol(?:l)?ment|assignment|'
    r'participant|user|visitor|cohorts?|arms?|groups?|buckets?|variants?)\s+)?(?:counts?|totals?|headcounts?)\b', re.I)
GROUP_HEADCOUNT = re.compile(
    r'\b(?:cohorts?|arms?|groups?|buckets?|variants?)\s+(?:headcounts?|(?:member|participant|enrol(?:l)?ment)\s+counts?)\b'
    r'|\bheadcounts?\s+(?:for|per|by|across)\s+(?:each |the )?(?:cohorts?|arms?|groups?|buckets?|variants?)\b', re.I)
ASSIGNMENT_SHARE = re.compile(r'\b(?:proportions?|distribution|shares?|ratios?|splits?|quotas?)\b', re.I)
NON_ASSIGNMENT_MEASURE = re.compile(r'\b(?:conversion|revenue|retention|churn|attrition|purchase|response)\s+'
                                    r'(?:proportions?|distribution|shares?|rates?|ratios?|quotas?)\b', re.I)
NUMERIC_SPLIT = re.compile(r'\b\d{1,3}(?:\.\d+)?\s*%?\s*[:/]\s*\d{1,3}(?:\.\d+)?\s*%?(?!\d)', re.I)
COUNT_DEVIATION = re.compile(
    r'인원.{0,12}(?:덜|더)\s*(?:들어왔|배정됐)|\b(?:got|received|had)\s+(?:(?:far|much)\s+)?(?:fewer|less|more)\b', re.I)
NON_EXPERIMENT_ALLOCATION = re.compile(
    r'예산|포트폴리오|리소스|자원\s*배분|부하\s*분산|로드\s*밸런싱|'
    r'\b(?:budget|portfolio|resource allocation|load balanc\w*)\b', re.I)
EXPECTED_SPLIT = re.compile(
    r'예정|계획|의도|기대|설정|목표|사전\s*등록'
    r'|\b(?:plan(?:ned)?|intended|expected|target|configured|protocol|allocation quotas?|'
    r'pre[ -]?(?:specified|registered)|set to|supposed to)\b', re.I)
OBSERVED_SPLIT = re.compile(
    r'실제|관측|집계|배정됐|할당됐|나뉘었|들어왔|'
    r'\b(?:actual|observed|reali[sz]ed|recorded|received|assigned|got|landed|landing)\b', re.I)
CHECK_SPLIT = re.compile(
    r'확인|점검|검정|검증|비교|일치|맞|대로|\b(?:check|match|compare|verify|validat|confirm|consistent|audit)\w*\b'
    r'|\b(?:test(?:ing)?\s+(?:whether|if|for)|tell\s+(?:whether|if)|followed|aligned with)\b', re.I)
SPLIT_DEVIATION = re.compile(
    r'쏠림|쏠렸|어긋|불균형|불일치|벗어|치우치|'
    r'\b(?:drift|mismatch|imbalance|skew|discrepanc|uneven|malfunction)\w*\b', re.I)
ALLOCATION_ASPECT = '표본 배정 비율 점검'
SAMPLE_SIZE = re.compile(r'표본\s*(?:크기|수|규모)|\b(?:sample sizes?|participants per arm)\b', re.I)
POWER_PARAMETERS = re.compile(
    r'검정력|최소\s*(?:검출|탐지)\s*효과|기준\s*전환율|\b(?:power|MDE|minimum detectable effect|baseline conversion)\b', re.I)
SIZE_CALCULATION = re.compile(
    r'산정|계산|추산|필요\s*인원|\b(?:calculat\w*|estimat\w*|determin\w*|requir\w*)\b', re.I)
PARALLEL_TASK = re.compile(
    r'그리고|또\s*별도로|각각|추가로|\b(?:separately|and also|and then|and how|and what|as well as)\b', re.I)
CONVERSION_METRIC = re.compile(
    r'전환|구매율|활성화|\b(?:conversions?|activation|checkout rates?|purchase rates?|completion rates?|funnel rates?)\b', re.I)
COUNTING_UNIT = re.compile(
    r'분모|집계\s*단위|중복\s*(?:이벤트|방문|카운트|집계)|순\s*(?:방문자|사용자)'
    r'|\b(?:denominators?|counting units?|unit of analysis|distinct|unique|deduplicat\w*|one per)\b', re.I)
MEASURE_DEFINITION = re.compile(
    r'정의|계산|집계|기준|누구|어떻게|\b(?:defin|calculat|aggregat|count|specify|includ|choos)\w*\b', re.I)
CLAUSE_BOUNDARY = re.compile(r'(?<!\d)\.|\.(?!\d)|[。!！\n]|(?<=[?？])\s*')
NO_VALIDATION_EVIDENCE = re.compile(
    r'(?:검증|계산|산정|확인|점검)(?:을|를)?\s*(?:할\s*수\s*없|하지\s*않|하지\s*못)'
    r'|\b(?:did not|does not|cannot)\s+(?:check|calculat\w*|confirm|validat\w*)\b', re.I)
PRICE = r'가격|요금|구독료|이용료|\b(?:pric(?:e|es|ing)|fees?|rates?)\b'
CHANGE = (r'변경|인상|인하|개편|조정|바꾸|바꾼|바꿔|바꿨|올리|올린|올랐|오른|내리|내린|낮추|낮춘|'
          r'\b(?:chang|increas|decreas|rais|lower|hik|updat)\w*\b|\b(?:went|goes?)\s+(?:up|down)\b')
PRICE_CHANGE = re.compile(rf'(?:{PRICE}).{{0,28}}?(?:{CHANGE})|(?:{CHANGE}).{{0,28}}?(?:{PRICE})', re.I)
SUBSCRIPTION = re.compile(r'구독|요금제|멤버십|회원권|(?:유료|장기|연간|기존)\s*회원|'
                          r'\b(?:subscription|subscriber|membership)s?\b|\b(?:existing|paying)\s+members\b', re.I)
RENEWAL = re.compile(r'갱신|재구독|재결제|연장|이탈|해지|유지율|'
                     r'(?:다음|차기)\s*(?:(?:번|회차|달|결제일).{0,12}?)?결제|'
                     r'\b(?:renew|churn|cancel|retention)\w*\b|\bnext (?:(?:scheduled|recurring) )?payment\b', re.I)
RECURRING_PAYMENT = re.compile(r'자동\s*결제|정기\s*결제|\bauto[ -]?(?:pay|billing)\w*\b|'
                               r'\b(?:next|recurring)\s+billing\s+cycle\b', re.I)
PAYMENT_CONTINUITY = re.compile(r'유지|계속|이어졌|지속|중단|해지|끊겼|\b(?:keep|kept|continu\w*|'
                                r'stopp\w*|still pay\w*)\b', re.I)
OUTCOME_LINK = re.compile(r'영향|효과|전후|이후|비교|따른|뒤|후\s|후의|\b(?:impact|effect|after|following|before|compare)\w*\b', re.I)


def split_text(text, count, limit=TOKEN_LIMIT):
    """Keep all text, including late constraints; count includes special tokens."""
    if not isinstance(text, str) or not text:
        raise ValueError('nonempty text required')
    if count(text) <= limit:
        return [text]
    if len(text) < 2:
        raise ValueError('text cannot fit model token limit')
    middle = len(text) // 2
    return split_text(text[:middle], count, limit) + split_text(text[middle:], count, limit)


def expand_terms(question):
    """Three explicit public analytical aliases; never tied to a document ID."""
    aliases = ((ALIAS_PATTERNS['SRM'], 'SRM', 'SRM 표본 비율 불일치 sample ratio mismatch'),
               (ALIAS_PATTERNS['winsorization'], 'winsorization', '윈저화 이상치 처리 winsorization'),
               (ALIAS_PATTERNS['novelty'], 'novelty', '신기 효과 신규성 효과 novelty effect'))
    applied = [{'term': name, 'aliases': value} for pattern, name, value in aliases if re.search(pattern, question, re.I)]
    return question + ''.join('\n' + row['aliases'] for row in applied), applied


def alias_evidence(record, aliases):
    fields = fields_for_record(record)
    primary = ' '.join(text for field, text in fields if field not in ('validation', 'cautions', 'limitations'))
    checks = ' '.join(text for field, text in fields if field in ('validation', 'cautions', 'limitations'))
    hits = [{'term': row['term'], 'primary': bool(re.search(ALIAS_PATTERNS[row['term']], primary, re.I)),
             'checks': bool(re.search(ALIAS_PATTERNS[row['term']], checks, re.I))} for row in aliases]
    return {'supported': all(row['primary'] or row['checks'] for row in hits),
            'checks_only': any(not row['primary'] and row['checks'] for row in hits), 'matches': hits}


def alias_supported(record, aliases):
    return alias_evidence(record, aliases)['supported']


def lexical_question(question, aliases):
    # Appending every bilingual spelling would make production BM25 require them
    # all. Use one bounded canonical spelling for lexical matches only.
    for row in aliases:
        question = re.sub(ALIAS_PATTERNS[row['term']], LEXICAL_ALIASES[row['term']], question, flags=re.I)
    return question


def requested_topic_supported(record, question):
    pricing_policy = r'가격\s*정책|요금\s*정책|\bpric(?:e|ing)\s+polic(?:y|ies)\b'
    if not re.search(pricing_policy, question, re.I):
        return True
    primary = ' '.join(text for field, text in fields_for_record(record)
                       if field not in ('validation', 'cautions', 'limitations'))
    if not re.search(pricing_policy, primary, re.I):
        return False
    churn = r'이탈|\bchurn\b'
    return not re.search(churn, question, re.I) or bool(re.search(churn, primary, re.I))


def allocation_check_intent(question):
    if re.search(ALIAS_PATTERNS['SRM'], question, re.I) or ALLOCATION_ASPECT in question:
        return True
    if conversion_denominator_task(question) and not PARALLEL_TASK.search(question):
        return False
    experiment = bool(EXPERIMENT_CONTEXT.search(question))
    checks_split = bool(CHECK_SPLIT.search(question))
    checks_deviation = bool(SPLIT_DEVIATION.search(question))
    if (checks_split or checks_deviation) and (ALLOCATION_RATIO.search(question) or
                                               experiment and EXPERIMENT_GROUP_RATIO.search(question)):
        # The ratio names what to check, including a standalone aspect label.
        return experiment or not NON_EXPERIMENT_ALLOCATION.search(question)
    if experiment and any(
            GROUP_HEADCOUNT.search(clause) and ASSIGNMENT_SHARE.search(clause) and EXPECTED_SPLIT.search(clause)
            and (CHECK_SPLIT.search(clause) or SPLIT_DEVIATION.search(clause)) and not NON_ASSIGNMENT_MEASURE.search(clause)
            and (OBSERVED_SPLIT.search(clause) or not PROJECTED_COUNT.search(clause))
            for clause in CLAUSE_BOUNDARY.split(question)):
        return True
    measured_membership = bool(MEMBERSHIP_COUNTS.search(question))
    group_counts = measured_membership or bool(GROUP_COUNTS.search(question))
    if not experiment or not (ASSIGNMENT.search(question) or group_counts):
        return False
    observed = bool(OBSERVED_SPLIT.search(question)) or measured_membership and not PROJECTED_COUNT.search(question)
    expected = bool(EXPECTED_SPLIT.search(question))
    # Numeric splits can signal a mismatch without a diagnostic keyword. Keep them
    # tied to an experiment's participant assignment and a realized count/share.
    if checks_deviation or (group_counts and expected and COUNT_DEVIATION.search(question)):
        return True
    return observed and (checks_split and expected or
                         bool(NUMERIC_SPLIT.search(question)) and (checks_split or expected))


def power_sizing_task(text):
    return bool(SAMPLE_SIZE.search(text) and POWER_PARAMETERS.search(text) and SIZE_CALCULATION.search(text))


def conversion_denominator_evidence(text):
    return bool(CONVERSION_METRIC.search(text) and COUNTING_UNIT.search(text))


def conversion_denominator_task(question):
    clauses = [clause.strip() for clause in CLAUSE_BOUNDARY.split(question) if clause.strip()]
    if not clauses:
        return False
    requested = [clause for clause in clauses if clause.endswith(('?', '？'))] or clauses[-1:]
    return all(conversion_denominator_evidence(clause) and MEASURE_DEFINITION.search(clause) for clause in requested)


def focused_experiment_check(question):
    """Choose a passage-level check for single-purpose queries only."""
    if (has_independent_aspects(question) or PARALLEL_TASK.search(question) or
            question.count(',') >= 2 or requested_aspects(question)):
        return None
    if conversion_denominator_task(question):
        return conversion_denominator_evidence
    allocation = allocation_check_intent(question)
    sizing = power_sizing_task(question)
    if allocation and not sizing and not any(re.search(ALIAS_PATTERNS[key], question, re.I)
                                            for key in ('winsorization', 'novelty')):
        return allocation_check_intent
    if sizing and not allocation:
        return power_sizing_task
    return None


def filter_focused_check(result, base, passage_matches):
    """Keep candidates with task evidence and skip suggestions that lose the task."""
    exclusions = result['candidate_review'].setdefault('outside_practical_purpose', {})
    for kind in KINDS:
        groups = [result['sources'][kind]['data']['results'], result['additional_review_candidates'][kind]]
        unsupported = set()
        for record_id, row in {row['id']: row for rows in groups for row in rows}.items():
            record = base.get_item(record_id) or row
            passages = [sentence for field, text in fields_for_record(record)
                        if field in {'case_summary', 'approach', 'evidence', 'steps', 'validation'}
                        for sentence in re.split(r'(?<!\d)\.|\.(?!\d)|[!?。！？;\n]', text)]
            if not any(passage_matches(sentence) and not NO_VALIDATION_EVIDENCE.search(sentence) for sentence in passages):
                unsupported.add(record_id)
        for rows in groups:
            rows[:] = [row for row in rows if row['id'] not in unsupported]
        exclusions[kind] = sorted(set(exclusions.get(kind, ())) | unsupported)
    result['query_suggestions'] = []
    if any(result['additional_review_candidates'].values()):
        result['next_step'] = 'review_library_research'
    elif not any(result['sources'][kind]['data']['results'] for kind in KINDS):
        result['next_step'] = 'report_library_gap'


def price_renewal_intent(text):
    return bool(PRICE_CHANGE.search(text) and (
        (SUBSCRIPTION.search(text) and RENEWAL.search(text)) or
        (RECURRING_PAYMENT.search(text) and PAYMENT_CONTINUITY.search(text))))


def price_renewal_supported(record):
    # Keep the relationship in a reported passage, not scattered terms or suggested applications.
    for field, text in fields_for_record(record):
        if field in {'case_summary', 'summary', 'approach', 'evidence'}:
            for passage in re.split(r'(?<!\d)\.|\.(?!\d)|[!?。！？;\n]', text):
                if price_renewal_intent(passage) and OUTCOME_LINK.search(passage):
                    return True
    return False


def allocation_validation_match(record, question, types):
    # A validity check can travel across designs. A request about a source's
    # design still needs evidence in that source, as do named methods and types.
    if randomized_source_requested(question) and not randomized_source_supported(record):
        return False
    validation_question = re.sub(RANDOMIZED_DESIGN, ' ', question, flags=re.I)
    return explicit_match(record, validation_question, types)


def first_search_allocation_candidates(base, question, types, limit, constraint_exclusions=None):
    if not allocation_check_intent(question) or question_scope(question)['status'] == 'unsupported_action':
        return {kind: [] for kind in KINDS}
    normalized = base.search(LEXICAL_ALIASES['SRM'], types, limit)
    additions = {kind: [] for kind in KINDS}
    for kind, source in normalized['sources'].items():
        if source['status'] != 'ok':
            raise RuntimeError('allocation terminology search failed')
        for hit in source['data']['results']:
            record = base.get_item(hit['id'])
            if not record or hit.get('search_match', {}).get('kind') != 'validation':
                continue
            passage = next(((field, text) for field, text in fields_for_record(record)
                            if field in {'validation', 'approach'} and re.search(ALIAS_PATTERNS['SRM'], text, re.I)), None)
            if passage is None:
                continue
            if not allocation_validation_match(record, question, types):
                if constraint_exclusions is not None:
                    constraint_exclusions[kind].append(record['id'])
                continue
            field, text = passage
            candidate = deepcopy(record)
            candidate.update(candidate_origin='additional_hybrid', candidate_match='allocation_lexical',
                             candidate_fit='partial_evidence',
                             aspect_matches=[{'aspect': ALLOCATION_ASPECT, 'field': field, 'excerpt': text[:280],
                                              'scope': 'reuse_proposal' if field == 'validation' else 'case_description'}],
                             search_match={'kind': 'validation', 'label': ALLOCATION_ASPECT,
                                           'evidence_scope': 'partial_validation_not_full_coverage'},
                             evidence_guard={'scope': 'validation_candidate',
                                             'scope_limit': '표본 배정 비율 점검에 참고할 수 있다.'})
            additions[kind].append(candidate)
    return additions


def refine_review_candidates(result, base, question, question_types, limit):
    """Use explicitly requested relationships only for additions and linked partial results."""
    rejected = {kind: [] for kind in KINDS}
    add_allocation = first_search_allocation_candidates(base, question, question_types, limit, rejected)
    result['candidate_review'].update(
        allocation_ratio_check=allocation_check_intent(question) and question_scope(question)['status'] != 'unsupported_action',
        allocation_constraint_mismatch=rejected)
    needs_price_evidence = result['candidate_review'].get('require_price_renewal_evidence', False)
    for kind in KINDS:
        direct = {row['id'] for row in result['sources'][kind]['data']['results']}
        combined = {row['id']: row for row in add_allocation[kind] if row['id'] not in direct and
                    (not needs_price_evidence or price_renewal_supported(row))}
        for row in result['additional_review_candidates'][kind]:
            combined.setdefault(row['id'], row)
        result['additional_review_candidates'][kind] = list(combined.values())[:min(limit, 2)]
    if any(result['additional_review_candidates'].values()):
        result['next_step'] = 'review_library_research'
    return result


def enforce_randomized_source(result, base):
    """Keep the source-design constraint across each first-search candidate route."""
    rejected = result['candidate_review']['allocation_constraint_mismatch']
    for kind in KINDS:
        groups = [result['sources'][kind]['data']['results'],
                  result['additional_review_candidates'][kind],
                  result.get('aspect_review_candidates', {}).get(kind, [])]
        unsupported = {row['id'] for group in groups for row in group
                       if not randomized_source_supported(base.get_item(row['id']) or row)}
        for group in groups:
            group[:] = [row for row in group if row['id'] not in unsupported]
        rejected[kind] = list(dict.fromkeys(rejected[kind] + sorted(unsupported)))
    if any(result.get('aspect_review_candidates', {}).values()) or any(result['additional_review_candidates'].values()):
        result['next_step'] = 'review_library_research'
    elif any(result['sources'][kind]['data']['results'] for kind in KINDS):
        result['next_step'] = 'review_relevance'
    else:
        result['next_step'] = 'report_library_gap'


def filter_price_renewal_direct(result):
    excluded = {}
    for kind in KINDS:
        source = result['sources'][kind]['data']
        kept, removed = [], []
        for row in source['results']:
            if price_renewal_supported(row):
                kept.append(row)
            else:
                removed.append(row['id'])
        source['results'] = kept
        excluded[kind] = removed
    result['candidate_review']['direct_without_price_renewal_evidence'] = excluded
    # Word pairs such as "price change" drop the renewal outcome. Explicit
    # partial searches still run through the original relationship check.
    result['query_suggestions'] = []
    if not any(result['additional_review_candidates'].values()) and not any(
            result['sources'][kind]['data']['results'] for kind in KINDS):
        result['next_step'] = 'report_library_gap'


@contextmanager
def offline_network():
    """Deny network during local inference, including accidental SDK downloads."""
    values = {'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'DO_NOT_TRACK': '1', 'ANONYMIZED_TELEMETRY': 'False'}
    previous = {key: os.environ.get(key) for key in values}
    original = (socket.socket.connect, socket.create_connection, socket.getaddrinfo)
    def deny(*args, **kwargs):
        raise RuntimeError('trial CPU worker: external network disabled')
    try:
        os.environ.update(values)
        socket.socket.connect = socket.create_connection = socket.getaddrinfo = deny
        yield
    finally:
        socket.socket.connect, socket.create_connection, socket.getaddrinfo = original
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def model_identity(cache):
    cache = Path(cache).resolve()
    models = [p for p in cache.rglob('model_optimized.onnx')
              if 'paraphrase-multilingual-minilm-l12-v2' in str(p).casefold()]
    if len(models) != 1:
        raise ValueError('local MiniLM model missing or ambiguous; run explicit --download-model during installation')
    directory = models[0].parent
    hashes = {}
    for name in MODEL_FILES:
        path = (directory / name).resolve(strict=True)
        if not path.is_relative_to(cache):
            raise ValueError('model file outside configured cache')
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        hashes[name] = digest.hexdigest()
    return directory, {'model': MODEL, 'model_files_sha256': hashes, 'model_token_limit': TOKEN_LIMIT,
                       'dimensions': 384, 'provider': 'CPUExecutionProvider'}


def token_counter(directory):
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return lambda text: len(tokenizer.encode(text).ids)


def cpu_encode(question, cache):
    """No query files/cache/logs; return one vector for every token-safe piece."""
    with offline_network():
        directory, metadata = model_identity(cache)
        count = token_counter(directory)
        pieces = split_text(question, count)
        from fastembed import TextEmbedding
        model = TextEmbedding(model_name=MODEL, cache_dir=str(cache), local_files_only=True,
                              threads=2, providers=['CPUExecutionProvider'])
        model.model.tokenizer.enable_truncation(max_length=TOKEN_LIMIT)
        vectors = [vector.tolist() for vector in model.embed(pieces, batch_size=8)]
        if len(vectors) != len(pieces):
            raise ValueError('CPU query vector count mismatch')
        return {'metadata': metadata, 'vectors': vectors,
                'query_chunk_count': len(pieces), 'max_query_chunk_tokens': max(map(count, pieces))}


class LocalCPUEncoder:
    def __init__(self, model_cache=None, model_python=None):
        self.cache = Path(model_cache or os.environ.get('ANALYSIS_RECIPE_MODEL_CACHE') or ROOT / '.cache/search-model').resolve()
        self.python = str(model_python or os.environ.get('ANALYSIS_RECIPE_MODEL_PYTHON') or sys.executable)
        self.metadata = None
        self.diagnostics = {}

    def encode(self, text):
        # A dedicated child isolates socket denial from MCP stdio and never writes queries.
        result = subprocess.run([self.python, '-X', 'utf8', str(Path(__file__).resolve()), '--encode'],
            input=json.dumps({'question': text, 'model_cache': str(self.cache)}, ensure_ascii=False),
            encoding='utf8', text=True, capture_output=True, timeout=120,
            env={**os.environ, 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'DO_NOT_TRACK': '1'})
        if result.returncode:
            # Do not echo a subprocess traceback/stderr which could contain question text.
            raise RuntimeError('local CPU model unavailable or encoding failed; no BM25 fallback and no download')
        try:
            response = json.loads(result.stdout)
            self.metadata = response['metadata']
            self.diagnostics = {key: response[key] for key in ('query_chunk_count', 'max_query_chunk_tokens')}
            return response['vectors']
        except (ValueError, KeyError, TypeError):
            raise RuntimeError('local CPU model returned an invalid response') from None


def evidence_fit(evidence, is_validation, exact_alias_match, similarity, min_similarity):
    """Triage by field-level support. The reviewer still decides whether a candidate answers the question."""
    coverage = evidence.get('anchor_coverage', 0.)
    anchors = evidence.get('check_anchors' if is_validation else 'primary_anchors', [])
    specific = set(anchors) - BROAD_QUERY_TERMS
    if exact_alias_match or (is_validation and evidence.get('supported_tasks')):
        return 'partial_evidence' if is_validation else 'topic_evidence'
    if similarity is not None and specific and similarity >= EVIDENCE_MIN_SIMILARITY:
        if coverage >= EVIDENCE_MIN_COVERAGE:
            return 'partial_evidence' if is_validation else 'topic_evidence'
        if len(specific) >= 2 and similarity >= min_similarity:
            return 'partial_evidence'
    return 'weak_evidence'


def weak_candidate(row, evidence, is_validation, similarity):
    anchor_key = 'check_anchors' if is_validation else 'primary_anchors'
    anchors = set(evidence.get(anchor_key, [])) - BROAD_QUERY_TERMS
    check_fields = {'validation', 'cautions', 'limitations'}
    passages = []
    for field, text in fields_for_record(row):
        if field == 'keywords' or (field in check_fields) != is_validation:
            continue
        offsets = [i for anchor in anchors if (i := text.casefold().find(anchor.casefold())) >= 0]
        if offsets:
            start = max(0, min(offsets) - 50)
            passages.append((len(offsets), field, text[start:start + 220]))
    best = max(passages, key=lambda item: item[0], default=None)
    return {'id': row['id'], 'title': row['title'], 'supporting_similarity': similarity,
            'anchor_coverage': evidence.get('anchor_coverage', 0.), 'matched_anchors': sorted(anchors),
            'related_evidence': {'field': best[1], 'excerpt': best[2]} if best else None,
            'review_status': 'withheld_weak_evidence'}


def candidates_for_review(original, hybrid, limit, min_similarity=ADDITIONAL_REVIEW_MIN_SIMILARITY,
                          lexical_matches=None, *, rank_by_evidence=False, require_price_renewal=False):
    """Keep BM25 intact and apply the similarity threshold to additions without lexical support."""
    if not 0 <= min_similarity <= 1:
        raise ValueError('candidate similarity must be between 0 and 1')
    result = deepcopy(original)
    additions = {kind: [] for kind in KINDS}
    overlap_ids = {kind: [] for kind in KINDS}
    below_threshold = {kind: [] for kind in KINDS}
    weak_evidence = {kind: [] for kind in KINDS}
    wrong_purpose = {kind: [] for kind in KINDS}
    canonical = bool(hybrid.get('hybrid_trial', {}).get('applied_aliases'))
    for kind in KINDS:
        baseline_rows = original['sources'][kind]['data']['results']
        hybrid_rows = hybrid['sources'][kind]['data']['results']
        hybrid_ids = {row['id'] for row in hybrid_rows}
        baseline_ids = {row['id'] for row in baseline_rows}
        overlap_ids[kind] = [row['id'] for row in baseline_rows if row['id'] in hybrid_ids]
        for row in hybrid_rows:
            if row['id'] in baseline_ids:
                continue
            if require_price_renewal and not price_renewal_supported(row):
                wrong_purpose[kind].append(row['id'])
                continue
            evidence = row['evidence_guard']
            is_validation = evidence['scope'] == 'validation_candidate'
            field = 'check_similarity' if is_validation else 'primary_similarity'
            similarity = evidence.get(field)
            lexical_kind = (lexical_matches or {}).get(kind, {}).get(row['id'])
            exact_alias_match = canonical and lexical_kind == ('validation' if is_validation else 'topic')
            fit = None
            if rank_by_evidence:
                fit = evidence_fit(evidence, is_validation, exact_alias_match, similarity, min_similarity)
                if fit == 'weak_evidence':
                    weak_evidence[kind].append(weak_candidate(row, evidence, is_validation, similarity))
                    continue
            elif not exact_alias_match and (similarity is None or similarity < min_similarity):
                below_threshold[kind].append({'id': row['id'], 'supporting_similarity': similarity})
                continue
            candidate = deepcopy(row)
            candidate['candidate_origin'] = 'additional_hybrid'
            candidate['candidate_match'] = 'canonical_lexical' if exact_alias_match else 'embedding_supported'
            candidate['supporting_similarity'] = similarity
            if fit is not None:
                candidate['candidate_fit'] = fit
                if not exact_alias_match and is_validation and evidence.get('supported_tasks'):
                    candidate['candidate_match'] = 'curated_task'
            additions[kind].append(candidate)
        if rank_by_evidence:
            # Stable ties keep the existing r2 order. Validation matches stay review candidates.
            additions[kind].sort(key=lambda row: (row['candidate_fit'] != 'topic_evidence',
                row['candidate_match'] != 'canonical_lexical', -row['evidence_guard'].get('anchor_coverage', 0.)))
        additions[kind] = additions[kind][:min(limit, 2)]
    result['search_mode'] = 'bm25_with_additional_review'
    result['additional_review_candidates'] = additions
    result['candidate_review'] = {'min_similarity': min_similarity, 'overlap_ids': overlap_ids,
                                  'below_threshold': below_threshold}
    if rank_by_evidence:
        result['candidate_review'].update(rank_by_evidence=True, weak_evidence=weak_evidence,
            strong_evidence_min_similarity=EVIDENCE_MIN_SIMILARITY, strong_evidence_min_coverage=EVIDENCE_MIN_COVERAGE)
    if require_price_renewal:
        result['candidate_review'].update(require_price_renewal_evidence=True,
                                          without_price_renewal_evidence=wrong_purpose)
    if any(additions.values()):
        result['next_step'] = 'review_library_research'
    return result


class TrialLibrary:
    def __init__(self, base, index_path=None, encoder=None, model_cache=None, model_python=None):
        self.base = base
        self.root, self.catalog, self.types, self.counts = base.root, base.catalog, base.types, base.counts
        self.node = base.node
        index_path = Path(index_path or self.root / 'data/hybrid-public-index.json')
        if not index_path.is_file():
            raise FileNotFoundError('public hybrid index missing; install the complete trial ZIP')
        index = json.loads(index_path.read_text(encoding='utf8'))
        if index.get('format_version') != 1 or index.get('catalog_sha256') != freeze_digest(self.catalog):
            raise ValueError('public index catalog hash mismatch')
        self.metadata = index['metadata']
        if any(self.metadata.get(key) != value for key, value in
               {'model': MODEL, 'model_token_limit': TOKEN_LIMIT, 'dimensions': 384, 'provider': 'CPUExecutionProvider'}.items()):
            raise ValueError('public index model identity mismatch')
        file_hashes = self.metadata.get('model_files_sha256', {})
        if set(file_hashes) != set(MODEL_FILES) or any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value) for value in file_hashes.values()):
            raise ValueError('public index model file hash identity incomplete')
        self.records = [dict(row, kind=kind) for kind in KINDS for row in self.catalog[kind]]
        self.chunks, self.vectors = index['chunks'], index['document_vectors']
        if not self.chunks or len(self.chunks) != len(self.vectors) or any(len(v) != 384 for v in self.vectors):
            raise ValueError('public index vector shape mismatch')
        self.prepared = prepare_fields(self.chunks, self.vectors, self.records)
        self.encoder = encoder or LocalCPUEncoder(model_cache, model_python)
        self.policy = json.loads((self.root / 'config/hybrid_relevance_policy.json').read_text(encoding='utf8'))
        self.info = {**base.info, 'search_mode': 'local_cpu_hybrid_trial', 'model': MODEL,
                     'model_token_limit': TOKEN_LIMIT, 'provider': 'CPUExecutionProvider',
                     'paid_api_calls': 0, 'external_network': False, 'query_persistence': False,
                     'index_catalog_sha256': index['catalog_sha256'], 'notice': TRIAL_NOTICE}

    def get_item(self, item_id):
        return self.base.get_item(item_id)

    def list_types(self):
        return self.base.list_types()

    def _validate(self, question, question_types, limit):
        if not isinstance(question, str) or not question.strip():
            raise ValueError('분석 주제어를 입력하세요.')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
            raise ValueError('검색 수는 1~5 사이여야 합니다.')
        codes = question_types or re.findall(r'\b[AD]\d{2}\b', question, re.I)
        if not isinstance(codes, list) or any(not isinstance(code, str) for code in codes):
            raise ValueError('질문 유형 목록이 필요합니다.')
        codes = [code.upper() for code in codes]
        if set(codes) - self.types.keys():
            raise ValueError('알 수 없는 질문 유형입니다.')
        return codes

    def search(self, question, question_types=None, limit=5):
        return self._hybrid(question, question_types, limit)

    def _hybrid(self, question, question_types, limit, original=None, lexical_matches=None):
        codes = self._validate(question, question_types, limit)
        expanded, aliases = expand_terms(question)
        vectors = self.encoder.encode(expanded)
        if any(self.encoder.metadata.get(key) != self.metadata.get(key) for key in IDENTITY_KEYS):
            raise ValueError('query/document model identity mismatch; reinstall the matching local model')
        if not vectors or any(len(v) != 384 or not all(math.isfinite(float(x)) for x in v) for v in vectors):
            raise ValueError('invalid CPU query vectors')
        job = {'records': self.records, 'queries': [{'id': 'local', 'text': lexical_question(question, aliases), 'question_types': codes}]}
        result = subprocess.run([self.node, str(self.root / 'tools/long_query_signals.js')],
            input=json.dumps(job, ensure_ascii=False), encoding='utf8', text=True,
            capture_output=True, timeout=20)
        if result.returncode:
            raise RuntimeError('local lexical search failed; not a library gap')
        lexical = json.loads(result.stdout)
        signals = {**lexical['queries'][0], 'primary_concepts': lexical['primary_concepts'],
                   'check_concepts': lexical['check_concepts']}
        if any(row['term'] == 'SRM' for row in aliases):
            signals['asks_checks'] = True
        dense = {kind: {} for kind in KINDS}
        scores = {row['id']: {'primary': None, 'checks': None} for row in self.records}
        for vector in vectors:
            for rid, fields in field_similarities(self.prepared, vector).items():
                for key, value in fields.items():
                    if value is not None and (scores[rid][key] is None or value > scores[rid][key]):
                        scores[rid][key] = value
            ranked = dense_rank(self.records, self.chunks, self.vectors, vector, question, codes,
                                min_similarity=.35, limit=len(self.records), enforce_constraints=False)
            for kind in KINDS:
                for row in ranked[kind]:
                    if row['id'] not in dense[kind] or row['score'] > dense[kind][row['id']]['score']:
                        dense[kind][row['id']] = row
        # Filter before top-k so unsupported generic topics cannot consume slots.
        evidence = {row['id']: alias_evidence(row, aliases) for row in self.records}
        allowed = {row['id'] for row in self.records if evidence[row['id']]['supported'] and requested_topic_supported(row, question)}
        for rid in allowed:
            if evidence[rid]['checks_only']:
                # A caution/validation mention cannot borrow its topic similarity.
                # Existing validation cosine/anchors or real sparse validation must pass.
                scores[rid]['primary'] = None
        sparse = {kind: [row for row in signals['bm25'][kind] if row['id'] in allowed and
                         (not evidence[row['id']]['checks_only'] or row.get('search_match', {}).get('kind') == 'validation')]
                  for kind in KINDS}
        if lexical_matches is not None:
            lexical_matches.update({kind: {row['id']: row.get('search_match', {}).get('kind')
                                  for row in rows} for kind, rows in sparse.items()})
        pools = {'bm25': sparse, 'embedding': {kind: sorted((row for row in dense[kind].values() if row['id'] in allowed), key=lambda r: (-r['score'], r['id'])) for kind in KINDS}}
        policy = dict(self.policy, top_k_per_kind=limit)
        guarded = recall_hybrid(self.records, pools, scores, signals, question, policy, codes)
        lookup = {row['id']: row for row in self.records}
        sources = {}
        for kind in KINDS:
            rows = []
            for hit in guarded['results'][kind]:
                # Always enforce complete original question, never just a split/alias.
                if not explicit_match(lookup[hit['id']], question, codes):
                    continue
                if hit['id'] not in allowed or (evidence[hit['id']]['checks_only'] and hit['evidence_guard']['scope'] != 'validation_candidate'):
                    continue
                row = deepcopy(lookup[hit['id']])
                row.pop('kind', None)
                row.update(score=hit['score'], evidence_guard=hit['evidence_guard'])
                if evidence[hit['id']]['checks_only']:
                    row['evidence_guard'].update(alias_evidence=evidence[hit['id']]['matches'],
                        scope_limit='명시 용어는 검증/주의 필드에만 있다. 부분 검증 관점이며 질문 전체의 근거나 해당 방법의 실행 검증이 아니다.')
                scope = hit['evidence_guard']['scope']
                row['search_match'] = {'kind': 'validation' if scope == 'validation_candidate' else 'topic',
                    'label': '부분 검증 관점' if scope == 'validation_candidate' else '주제 후보',
                    'evidence_scope': 'partial_validation_not_full_coverage' if scope == 'validation_candidate' else 'topic_candidate_not_relevance_judgment'}
                rows.append(row)
            sources[kind] = {'status': 'ok', 'data': {'results': rows}}
        found = any(sources[kind]['data']['results'] for kind in KINDS)
        original = original if original is not None else self.base.search(question, question_types, limit)
        if not all(original.get('sources', {}).get(kind, {}).get('status') == 'ok' for kind in KINDS):
            raise RuntimeError('original BM25 search failed; not a library gap')
        return {'question': question, 'sources': sources, 'query_suggestions': deepcopy(original.get('query_suggestions', [])),
                'search_mode': 'local_cpu_hybrid_trial', 'next_step': 'review_relevance' if found else 'report_library_gap',
                'notice': TRIAL_NOTICE, 'hybrid_trial': {
                    'applied_aliases': aliases, 'scope_check': guarded['scope_check'],
                    'query_anchors': guarded['query_anchors'], 'rejected': guarded['rejected'],
                    'provider': 'CPUExecutionProvider', 'paid_api_calls': 0, 'external_network': False,
                    **getattr(self.encoder, 'diagnostics', {})}}

    def compare(self, question, question_types=None, limit=5, *, lexical_matches=None):
        self._validate(question, question_types, limit)
        original = self.base.search(question, question_types, limit)
        hybrid = self._hybrid(question, question_types, limit, original=original, lexical_matches=lexical_matches)
        return {'bm25': original, 'hybrid': hybrid, 'provider': 'CPUExecutionProvider',
                'paid_api_calls': 0, 'external_network': False, 'query_persistence': False,
                'comparison_scope': 'same_question_same_catalog_original_bm25_vs_trial_candidates', 'notice': TRIAL_NOTICE}

    def compare_candidate_review(self, question, question_types=None, limit=5,
                                 min_similarity=ADDITIONAL_REVIEW_MIN_SIMILARITY, *, rank_by_evidence=False,
                                 refine_intent=False):
        lexical_matches = {}
        compared = self.compare(question, question_types, limit, lexical_matches=lexical_matches)
        compared['bm25_with_additional_review'] = candidates_for_review(
            compared['bm25'], compared['hybrid'], limit, min_similarity, lexical_matches,
            rank_by_evidence=rank_by_evidence, require_price_renewal=refine_intent and price_renewal_intent(question))
        if refine_intent:
            refined = compared['bm25_with_additional_review']
            scope = question_scope(question)
            if scope['status'] == 'unsupported_action':
                # Governed search must not use the comparator's generic word-pair
                # suggestions to reintroduce an out-of-scope request as partial results.
                for kind in KINDS:
                    refined['sources'][kind]['data']['results'] = []
                    refined['additional_review_candidates'][kind] = []
                refined.update(query_suggestions=[], next_step='report_library_gap', scope_check=scope)
                return compared
            codes = self._validate(question, question_types, limit)
            refine_review_candidates(refined, self.base, question, codes, limit)
            # When all additional results are removed, use the original BM25 hint.
            if not any(refined['additional_review_candidates'].values()):
                refined['next_step'] = compared['bm25']['next_step']
            if refined['candidate_review'].get('require_price_renewal_evidence'):
                if not has_independent_aspects(question):
                    filter_price_renewal_direct(refined)
            elif not compared['hybrid']['hybrid_trial']['applied_aliases']:
                apply_practical_intents(refined, self.catalog, question, codes, limit)
            if not refined['candidate_review'].get('require_price_renewal_evidence'):
                requested = requested_aspects(question)
                aspects = aspect_review_candidates(self.catalog, requested, question, codes, limit, refined)
                if requested:
                    refined['searched_aspects'] = [label for label, _, _ in requested]
                if any(aspects.values()):
                    refined['aspect_review_candidates'] = aspects
                    refined['next_step'] = 'review_library_research'
            passage_matches = focused_experiment_check(question)
            if passage_matches is not None:
                filter_focused_check(refined, self.base, passage_matches)
            if randomized_source_requested(question):
                enforce_randomized_source(refined, self.base)
        return compared

    def search_with_candidate_review(self, question, question_types=None, limit=5, *, rank_by_evidence=False,
                                     refine_intent=False):
        return self.compare_candidate_review(question, question_types, limit,
            rank_by_evidence=rank_by_evidence, refine_intent=refine_intent)['bm25_with_additional_review']


def build_public_index(job):
    """Extract documents only from a verified experiment cache; never copy query arrays."""
    with offline_network():
        import numpy as np
        directory, identity = model_identity(job['model_cache'])
        count = token_counter(directory)
        catalog = job['catalog']
        if job['catalog_sha256'] != freeze_digest(catalog):
            raise ValueError('frozen catalog hash mismatch')
        records = [dict(row, kind=kind) for kind in KINDS for row in catalog[kind]]
        chunks = [dict(chunk, text=piece) for row in records for chunk in chunks_for_record(row)
                  for piece in split_text(chunk['text'], count)]
        with np.load(job['vector_cache'], allow_pickle=False) as cached:
            key = str(cached['key'])
            matches = [metadata for metadata in job['embedding_metadata'] if metadata.get('vector_cache_key') == key]
            if len(matches) != 1:
                raise ValueError('vector cache identity not present in frozen embedding report')
            metadata = matches[0]
            if any(metadata.get(name) != identity[name] for name in IDENTITY_KEYS):
                raise ValueError('cached document model identity mismatch')
            if len(chunks) != metadata.get('chunk_count') or cached['documents'].shape != (len(chunks), 384):
                raise ValueError('cached public document chunk/vector shape mismatch')
            vectors = cached['documents']
            if not np.isfinite(vectors).all():
                raise ValueError('nonfinite public document vectors')
            return {'format_version': 1, 'catalog_sha256': freeze_digest(catalog), 'metadata': identity,
                    'source_vector_cache_key': key, 'chunks': chunks, 'document_vectors': vectors.tolist()}


if __name__ == '__main__':
    # Worker accepts stdin only. Errors never include the question or traceback.
    try:
        job = json.loads(sys.stdin.read())
        if sys.argv[1:] == ['--encode']:
            response = cpu_encode(job['question'], job['model_cache'])
        elif sys.argv[1:] == ['--build-index']:
            response = build_public_index(job)
        else:
            raise ValueError('unknown CPU worker action')
        print(json.dumps(response, ensure_ascii=False, allow_nan=False))
    except Exception:
        sys.stderr.write('Local CPU model/index operation failed. Check the installed model, hashes and index.\n')
        sys.exit(1)
