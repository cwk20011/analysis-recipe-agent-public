"""Recognize specific work questions and require the corresponding source evidence."""
import re

from retrieval_experiment import KINDS, explicit_match, fields_for_record

CHURN_OUTCOME = r'이탈|해지|탈퇴|갱신\s*포기|\b(?:churn|attrition|cancel\w*|nonrenew\w*|retention)\b'
MEMBERSHIP_CONTEXT = r'구독|멤버십|가입|계약|고객|가입자|\b(?:subscriptions?|members?|sign[ -]?ups?|customers?|subscribers?)\b'
FORECAST_TASK = r'예측|예측력|모델|점수화|\b(?:predict\w*|models?|scor\w*|forecast\w*)\b'
INPUT_PERIOD = (
    r'며칠|일치\s*로그|관찰\s*기간|행동\s*기록|가입\s*(?:이후|후|초기)|'
    r'(?:초기|첫)\s*(?:\d+\s*)?(?:주|개월|달|일)|\d+\s*(?:시간|일|주|개월)\s*(?:까지|동안|치)|'
    r'\bfirst\b.{0,32}\b(?:hours?|days?|weeks?|months?)\b|\b(?:observation|feature|lookback)[ -]+windows?\b')

TASKS = {
    'onboarding_dropoff_diagnosis': {
        'question': (
            r'온보딩|가입|체험\s*(?:시작|등록)|무료\s*체험|계정.{0,12}만들|\bonboarding\b|\bsign(?:ed)?[ -]?up\b|\bfree trial\b',
            r'초대|첫\s*(?:설정|작업|보고서|프로젝트|가치|행동)|활성화|튜토리얼|\bfirst\s+\w+\b|\binvit\w*\b|\bactivation\b',
            r'막히|막혀|막힌|적어|적다|적은|나가|이탈|포기|\b(?:leav\w*|drop[ -]?off\w*|friction|stuck|breaks? down)\b',
            r'진단|단계|이유|원인|퍼널|로그|기록|인터뷰|설문|리플레이|\b(?:diagnos\w*|funnel\w*|logs?|surveys?|event sequences?)\b',
        ),
        'evidence': (
            r'온보딩|가입|활성화|\bonboarding\b|\bactivation\b',
            r'이탈|포기|막히|\b(?:drop[ -]?off|friction|aband\w*)\b',
            r'퍼널|행동\s*기록|세그먼트|설문|원인\s*가설|\b(?:funnel\w*|event logs?|surveys?|segments?)\b',
        ),
        'label': '첫 활성화까지의 단계별 이탈 원인 진단',
    },
    'churn_observation_window': {
        'question': (MEMBERSHIP_CONTEXT, CHURN_OUTCOME, FORECAST_TASK, INPUT_PERIOD),
        'evidence': (
            r'구독|\bsubscription\b',
            r'이탈\s*예측|\bchurn\s+predict\w*\b',
            r'관찰\s*기간|\bobservation[ -]+window\b',
        ),
        'label': '구독 이탈 예측의 관찰 기간 비교',
    },
    'rare_stockout_evaluation': {
        'question': (
            r'품절|재고|\bstockouts?\b|\binventory\b',
            r'품절|바닥|떨어질|상품이\s*없는|\bstockouts?\b|\bout of stock\b',
            r'드물|몇\s*개\s*안|희귀|불균형|음성\s*사례|\brare\b|\bimbalan\w*\b',
            r'평가|예측|정확도|모델|\bevaluat\w*\b|\bpredict\w*\b',
        ),
        'evidence': (
            r'품절\s*(?:위험|예측)|\bstockouts?\s+predict\w*\b',
            r'불균형|희귀|\bimbalan\w*\b|\brare\b',
            r'모형|분류|평가|검증|\bclassifi\w*\b|\bevaluat\w*\b',
        ),
        'label': '희귀한 품절 사례를 놓치지 않는 평가',
    },
    'incremental_offer_targeting': {
        'question': (
            r'할인권|쿠폰|무료\s*크레딧|혜택|\b(?:coupons?|offers?|discounts?|credits?)\b',
            r'원래\s*(?:돌아|사|결제|구매)|안\s*(?:줘|주|받)도|안\s*(?:줬으면|주면|받았으면)|'
            r'없(?:어도|었으면)|결정을\s*바꿀|\b(?:without|incremental|uplift)\b',
            r'누구|어떤\s*(?:고객|이용자)|고객|이용자|사람|대상|\b(?:target\w*|customers?|users?)\b',
        ),
        'evidence': (
            r'업리프트|처치\s*효과|\buplift\b|\btreatment effects?\b|\bcate\b',
            r'대상\s*(?:선정|선택)|고객별|처치\s*대상|쿠폰\s*타겟팅|\b(?:polic(?:y|ies)|target\w*)\b',
        ),
        'label': '혜택이 행동을 바꾸는 고객의 선별',
    },
    'late_metric_alerts': {
        'question': (
            r'적재|데이터|지표|매출|\b(?:data|metrics?|revenue)\b',
            r'지연|늦을|늦게|뒤늦|\b(?:late|delay\w*)\b',
            r'알림|경보|\b(?:alarms?|alerts?)\b',
            r'묶|병합|연속|합치|세\s*번씩|\b(?:group|merg|duplicat|repeat)\w*\b',
        ),
        'evidence': (
            r'지연\s*데이터|\blate[ -]+data\b',
            r'이상\s*구간\s*병합|알림\s*(?:병합|중복)|\bmerg\w*\b.{0,40}\b(?:anomal\w*|alerts?)\b',
        ),
        'label': '데이터 지연 재검사와 이상 알림 병합',
    },
    'auc_aggregation': {
        'question': (
            r'(?<![a-z])auc(?![a-z])',
            r'배치|분할|일괄|\b(?:batches|batch|shards?|partitions?)\b',
            r'평균|평균값|\baverag\w*\b|\bmean\b',
            r'전체|전역|\b(?:global|full[ -]data|overall)\b',
        ),
        'evidence': (
            r'(?<![a-z])auc(?![a-z])',
            r'전역|전체|\b(?:global|overall)\b',
            r'배치|분할|\b(?:batches|batch|shards?|partitions?)\b',
            r'평균|\baverag\w*\b|\bmean\b',
        ),
        'label': '전체 AUC와 배치별 평균의 집계 검증',
    },
    'metric_definition_ownership': {
        'question': (
            r'지표|숫자|수치|\bmetrics?\b',
            r'계산식|지표\s*정의|쿼리|\bmetric\s+definitions?\b',
            r'변경\s*승인|담당자|변경\s*검토|\b(?:ownership|approval|governance)\b',
            r'팀마다|달라|한곳|통일|\b(?:consistent|align|centrali[sz]\w*)\b',
        ),
        'evidence': (
            r'지표|\bmetrics?\b',
            r'계산식|SQL|지표\s*정의|\bmetric\s+definitions?\b',
            r'승인|담당\s*조직|변경\s*(?:검토|점검)|\b(?:ownership|approval|governance)\b',
        ),
        'label': '공통 지표 정의와 변경 승인 절차',
    },
    'campaign_holdout': {
        'question': (
            r'메일|메시지|캠페인|\b(?:emails?|messages?|campaigns?)\b',
            r'미발송|보내지\s*않|안\s*보낸|\b(?:holdout|unsent)\b|\b(?:did not|don.t)\s+(?:send|receive)\b',
            r'추가\s*(?:구매|전환|매출)|증분|효과|\b(?:incremental|effect|lift)\b',
        ),
        'evidence': (
            r'캠페인|메시지|메일|\b(?:campaigns?|messages?|emails?)\b',
            r'미발송\s*비교군|\bholdout\b',
            r'효과\s*측정|증분|불확실성|\b(?:incremental|effect|lift)\b',
        ),
        'label': '미발송 비교군을 이용한 캠페인 효과 측정',
    },
}

METRIC_CONTEXT = (
    r'지표|활성\s*(?:사용자|이용자)|\b(?:metrics?|active users?|[dwm]au)\b',
    r'정의|집계|분모|계산식|\b(?:defin\w*|aggregat\w*|denominators?|formulas?)\b',
    r'통일|일관|표준|비교\s*가능|달라|맞추|같은|동일|\b(?:standardiz\w*|consisten\w*|align\w*|disagree|in sync)\b',
)
EXPERIMENT_CONTEXT = (
    r'실험|대조군|실험군|\ba\s*/\s*b\b|\b(?:experiment\w*|control group|treatment group)\b',
)
ASPECTS = (
    ('공통 지표 정의', METRIC_CONTEXT, (
        r'지표\s*(?:의\s*)?정의|계산식|\b(?:metric definitions?|semantic layer)\b',
        r'공동\s*관리|정본|일관성|\b(?:governance|centrali[sz]\w*)\b',
    ), {'case_summary', 'approach', 'evidence'}),
    ('지표 정의 변경과 책임', METRIC_CONTEXT + (
        r'변경|책임|담당|승인|\b(?:chang\w*|owner\w*|maintain\w*)\b',
    ), (
        r'정의|계산식|\b(?:defin\w*|formulas?)\b',
        r'승인|담당\s*조직|변경\s*검토|\b(?:approval|owner\w*)\b',
    ), {'case_summary', 'approach', 'evidence'}),
    ('실험 배정 시점', EXPERIMENT_CONTEXT + (
        r'배정.{0,12}(?:시점|먼저|이전|전\s*노출|보다)|노출.{0,18}배정|'
        r'\b(?:assign\w*|randomi[sz]\w*)\b.{0,30}\b(?:timing|before|after)\b',
    ), (
        r'배정\s*(?:시점|기록)|\b(?:assignment timing|assignment log)\b',
        r'노출|집단|\b(?:expos\w*|groups?)\b',
    ), {'validation', 'steps'}),
    ('중복 노출과 비교군 오염', EXPERIMENT_CONTEXT + (
        r'중복\s*노출|노출\s*오염|대조군.{0,12}오염|양쪽.{0,18}(?:봤|노출)|'
        r'\b(?:cross[- ]?expos\w*|contamination|both arms)\b',
    ), (
        r'배정|비교군|대조군|\b(?:assign\w*|holdout|control)\b',
        r'중복\s*노출|노출\s*오염|\b(?:cross[- ]?expos\w*|contamination)\b',
    ), {'validation', 'steps'}),
)


def _matches(text, patterns):
    return all(re.search(pattern, text, re.I) for pattern in patterns)


def practical_intents(question):
    return [name for name, task in TASKS.items() if _matches(question, task['question'])]


def practical_evidence(record, intents):
    primary = ' '.join(text for field, text in fields_for_record(record)
                       if field in {'case_summary', 'approach', 'evidence'})
    return [name for name in intents if _matches(primary, TASKS[name]['evidence'])]


def requested_aspects(question):
    return [(label, evidence, fields) for label, trigger, evidence, fields in ASPECTS
            if _matches(question, trigger)]


def aspect_review_candidates(catalog, requested, question, types, limit, current):
    """Search each requested aspect against curated passages; retain the passage's role."""
    groups = {kind: [] for kind in KINDS}
    if not requested:
        return groups
    for kind in KINDS:
        direct_ids = {row['id'] for row in current['sources'][kind]['data']['results']}
        matches = {}
        for row in catalog[kind]:
            if row['id'] in direct_ids or not explicit_match(row, question, types):
                continue
            passages = fields_for_record(row) + [
                ('steps', text) for text in (row.get('recipe') or {}).get('steps', [])]
            found = []
            for label, evidence, fields in requested:
                passage = next(((field, text) for field, text in passages
                                if field in fields and _matches(text, evidence)), None)
                if passage:
                    field, text = passage
                    found.append({'aspect': label, 'field': field, 'excerpt': text[:280],
                                  'scope': 'reuse_proposal' if field in {'validation', 'steps'} else 'case_description'})
            if found:
                matches[row['id']] = dict(row, aspect_matches=found, candidate_origin='aspect_search',
                    candidate_match='aspect_evidence', candidate_fit='partial_evidence',
                    search_match={'kind': 'validation', 'label': '관점별 확인 후보',
                                  'evidence_scope': 'partial_validation_not_full_coverage'})
        for label, _, _ in requested:
            match = next((row for row in matches.values() if row not in groups[kind]
                          and any(hit['aspect'] == label for hit in row['aspect_matches'])), None)
            if match is not None:
                groups[kind].append(match)
        groups[kind].extend(row for row in matches.values() if row not in groups[kind])
        groups[kind] = groups[kind][:min(limit, 2)]
    return groups


def has_independent_aspects(question):
    return bool(re.search(r'[;\n·]|(?:그리고|또)\s*별도로|\bseparately\b', question, re.I))


def apply_practical_intents(result, catalog, question, types, limit):
    intents = practical_intents(question)
    if not intents:
        return
    # Preserve other perspectives when the question explicitly asks for them separately.
    restrict = not has_independent_aspects(question)
    ignored = {}
    for kind in KINDS:
        direct = result['sources'][kind]['data']['results']
        # A direct result must cover the requested task. A result for one of
        # several tasks can still be reviewed as partial evidence.
        kept = [row for row in direct if not restrict or len(practical_evidence(row, intents)) == len(intents)]
        result['sources'][kind]['data']['results'] = kept
        direct_ids = {row['id'] for row in kept}
        ignored[kind] = [row['id'] for row in direct if row['id'] not in direct_ids]
        additions = {row['id']: row for row in result['additional_review_candidates'][kind]}
        eligible = []
        for row in catalog[kind]:
            matches = practical_evidence(row, intents)
            rid = row['id']
            if not matches or rid in direct_ids or not explicit_match(row, question, types):
                continue
            label = '·'.join(TASKS[name]['label'] for name in matches)
            evidence = dict(additions.get(rid, {}).get('evidence_guard', {}), scope='validation_candidate',
                            supported_practical_intents=matches, scope_limit=label + '에 참고할 자료다.')
            eligible.append(dict(row, candidate_origin='additional_hybrid', candidate_match='practical_intent',
                                 candidate_fit='partial_evidence', evidence_guard=evidence,
                                 search_match={'kind': 'validation', 'label': label,
                                               'evidence_scope': 'partial_validation_not_full_coverage'}))
        if not restrict:
            eligible_ids = {row['id'] for row in eligible}
            eligible.extend(row for rid, row in additions.items() if rid not in eligible_ids)
        result['additional_review_candidates'][kind] = eligible[:min(limit, 2)]
    result['candidate_review'].update(practical_intents=intents, restrict_practical_purpose=restrict,
                                      outside_practical_purpose=ignored)
    if restrict:
        # The task was checked against the whole snapshot. Keep explicit
        # aspect searches but skip generic word-pair suggestions.
        result['query_suggestions'] = []
    if any(result['additional_review_candidates'].values()):
        result['next_step'] = 'review_library_research'
    elif any(result['sources'][kind]['data']['results'] for kind in KINDS):
        result['next_step'] = 'review_relevance'
    else:
        result['next_step'] = 'report_library_gap'
