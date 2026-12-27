"""Conservative experimental request-scope hints, separate from semantic relevance."""
import copy
import re

ANALYTICAL=re.compile(
    r'분석|검증|평가|추정|예측|측정|인과|업리프트|탄력성|정합성|이탈률|전환율|퍼널|누락|중복|원인|실험|'
    r'(?<![a-z])a\s*/\s*b(?![a-z])|\b(?:analy[sz]e?|analysis|validat\w*|evaluat\w*|estimat\w*|predict\w*|'
    r'measur\w*|causal\w*|uplift|elasticity|reconciliation|conversion|dropoff|drop-off|missing|duplicate|experiment\w*)\b',re.I)
UI=re.compile(r'화면|메뉴|버튼|클릭|눌러|눌러야|브라우저|\b(?:browser|screen|menu|button|click|settings)\b',re.I)
UI_ACTION=re.compile(r'어디|눌러|클릭|메뉴|사용법|설정|취소하는|바꾸려|\b(?:how\s+(?:do|can|to)|which\s+(?:button|menu)|click|settings|cancel|change)\b',re.I)
DB=re.compile(r'데이터베이스|(?<![a-z])(?:db|sql)(?![a-z])|\bdatabase\b',re.I)
PERFORMANCE=re.compile(r'인덱스|튜닝|실행\s*계획|응답\s*시간|성능|\b(?:index|tuning|tune|execution\s+plan|performance|latency)\b',re.I)
DEVICE=re.compile(r'와이파이|공유기|프린터|드라이버|노트북|냉각|\b(?:wi-?fi|router|printer|driver|laptop)\b',re.I)
CONFIGURE=re.compile(r'설정|설치|복구|연결|비밀번호|팬\s*속도|\b(?:settings|install\w*|configur\w*|connect\w*|password|repair)\b',re.I)


def question_scope(question):
    if not isinstance(question,str) or not question.strip():raise ValueError('nonempty question required')
    if ANALYTICAL.search(question):return {'status':'candidate_search','reason':'analytical_goal_present'}
    if DEVICE.search(question) and CONFIGURE.search(question):
        return {'status':'unsupported_action','reason':'device_configuration_without_analytical_goal'}
    if DB.search(question) and PERFORMANCE.search(question):
        return {'status':'unsupported_action','reason':'database_performance_without_analytical_goal'}
    if UI.search(question) and UI_ACTION.search(question):return {'status':'unsupported_action','reason':'ui_usage_without_analytical_goal'}
    return {'status':'candidate_search','reason':'no_explicit_out_of_scope_action'}


def unsupported_search(question):
    scope = question_scope(question)
    if scope['status'] != 'unsupported_action':
        return None
    return {'question': question,
            'sources': {kind: {'status': 'ok', 'data': {'results': []}} for kind in ('recipes', 'references')},
            'scope_check': scope, 'query_suggestions': [], 'next_step': 'review_library_research'}


def apply_scope(question,results):
    if set(results)!={'recipes','references'} or any(not isinstance(v,list) for v in results.values()):
        raise ValueError('both ranked kinds required')
    scope=question_scope(question)
    blocked=scope['status']=='unsupported_action'
    return {'results':{'recipes':[],'references':[]} if blocked else copy.deepcopy(results),'scope_check':scope,
            'suppressed_ids':[r['id'] for rows in results.values() for r in rows] if blocked else [],
            'notice':'규칙 기반 범위 힌트다. 후보의 의미적 관련성이나 분석 적합성을 보증하지 않는다.'}
