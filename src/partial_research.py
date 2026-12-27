"""빈 복합 검색의 부분 자료 발견·검토. 관련성은 호출 모델이 판단한다."""
from copy import deepcopy
from html import unescape
import re

KINDS=('recipes','references')
REVIEW_EXCLUSION_CODES = ('topic_mismatch', 'method_or_scope_mismatch', 'insufficient_evidence', 'redundant', 'other')


def discover(search, original, question, question_types, limit, when_rejected=False):
    state={'status':'not_needed','searches':[],'candidates':{k:[] for k in KINDS}}
    sources=original.get('sources',{})
    if not all(sources.get(k,{}).get('status')=='ok' and (when_rejected or not sources[k].get('data',{}).get('results')) for k in KINDS):
        return state
    queries=[]
    for row in original.get('query_suggestions',[]):
        q=row.get('query') if isinstance(row,dict) else None
        if isinstance(q,str) and 0<len(q.strip())<=500 and row.get('scope')=='partial_question':
            q=q.strip()
            if re.search(r'준\s*실험|quasi[ -]?experiment|자연\s*실험|natural experiment',question,re.I) and not re.search(r'준\s*실험|quasi[ -]?experiment',q,re.I):
                q='준실험 '+q
            if re.search(r'비교\s*실험|통제\s*실험|controlled[ -]+(?:experiment|trial)',question,re.I) and not re.search(r'비교\s*실험|통제\s*실험|controlled[ -]+(?:experiment|trial)',q,re.I):
                q='비교 실험 '+q
            if q.casefold()!=question.strip().casefold() and q.casefold() not in {x.casefold() for x in queries}:
                queries.append(q)
        if len(queries)==3:break
    if not queries:return state
    state['status']='ok'
    types=question_types or [x.upper() for x in re.findall(r'\b[AD]\d{2}\b',question,re.I)]
    for query in queries:
        try:
            response=search(query,types,min(limit,2))
            groups=response['sources']
            good=all(groups.get(k,{}).get('status')=='ok' for k in KINDS)
        except Exception:
            good=False
        state['searches'].append({'query':query,'status':'ok' if good else 'error'})
        if not good:
            state['status']='error';continue
        for kind in KINDS:
            for record in groups[kind].get('data',{}).get('results',[]):
                if record['id'] in {r['id'] for r in sources[kind].get('data',{}).get('results',[])}:continue
                existing=next((r for r in state['candidates'][kind] if r['id']==record['id']),None)
                if existing:
                    if query not in existing['matched_queries']:existing['matched_queries'].append(query)
                    continue
                if len(state['candidates'][kind])>=min(limit,3):continue
                row=deepcopy(record)
                row.update(coverage_scope='partial_question',matched_queries=[query])
                if isinstance(row.get('search_match'),dict):
                    row['subquery_match']=row['search_match']
                row['search_match']={'kind':'partial','label':'부분 관점',
                    'evidence_scope':'partial_question_not_full_coverage'}
                state['candidates'][kind].append(row)
    return state


def preview(state, decisions=None):
    out=deepcopy(state)
    out.pop('trace_aspects', None)
    out.pop('trace_exclusions', None)
    for kind in KINDS:
        compact=[]
        for row in out['candidates'][kind]:
            keys=('id','title','source_url','question_types','case_summary','summary','coverage_scope',
                  'matched_queries','search_match','subquery_match','limitations','candidate_origin',
                  'candidate_match','supporting_similarity','candidate_fit','aspect_matches')
            short={k:row[k] for k in keys if k in row}
            short['approach']=row.get('approach',[])[:2]
            short['evidence']=row.get('evidence',[])[:1]
            recipe=row.get('recipe') or {}
            short['reuse_checks']=recipe.get('validation',[])[:2]
            short['reuse_cautions']=recipe.get('outputs_and_cautions',{}).get('cautions',[])[:2]
            compact.append(short)
        out['candidates'][kind]=compact
    out['review_required']=any(out['candidates'].values())
    reviewed={row['id'] for row in decisions or []}
    out['unreviewed_ids']=sorted({row['id'] for rows in out['candidates'].values()
                                  for row in rows}-reviewed)
    out['review_status']=('blocked_error' if state['status']=='error' else
                          'unreviewed' if out['unreviewed_ids'] else
                          'completed' if out['review_required'] else 'not_required')
    if state['status']=='error':
        out['review_instruction']='부분 검색 오류를 해결한 뒤 begin_library_research로 다시 시작하세요. 오류는 자료 부재가 아닙니다.'
    elif out['unreviewed_ids']:
        out['review_instruction']='미검토 ID별 partial_reviews를 제출하세요. 무관으로 자동 제외하지 않으며 검토 전 웹 검색·렌더는 차단됩니다.'
    return out


def normalize_reviews(values, *, carried_ids=()):
    if values is None:return []
    if not isinstance(values,list) or len(values)>6+len(carried_ids):raise ValueError('부분 후보별 partial_reviews 목록이 필요합니다')
    out=[]
    for row in values:
        if isinstance(row,dict) and isinstance(row.get('id'),str) and row['id'] in carried_ids:
            continue
        if not isinstance(row,dict) or not isinstance(row.get('id'),str) or not row['id'].strip() or not isinstance(row.get('relevant'),bool):
            raise ValueError('부분 검토에는 id와 relevant(boolean)이 필요합니다')
        item={'id':row['id'],'relevant':row['relevant']}
        reason_code = row.get('reason_code')
        if reason_code is not None:
            if item['relevant'] or reason_code not in REVIEW_EXCLUSION_CODES:
                raise ValueError('제외 이유 코드는 관련 없음으로 판단한 후보에만 지정하세요')
            item['reason_code'] = reason_code
        for field in ('reason','contribution','not_covered'):
            value=row.get(field,'')
            if not isinstance(value,str) or len(value)>1500:raise ValueError('부분 검토 문구 형식이 잘못됐습니다')
            if re.search(r'https?://|www\.|\]\s*\(|\[[^\]]+\]\s*:|<\s*a\b',unescape(value),re.I):
                raise ValueError('부분 검토에 주소를 넣지 말고 자료 ID를 사용하세요')
            item[field]=value.strip()
        if not item['reason'] or (item['relevant'] and not all(item[k] for k in ('contribution','not_covered'))):
            raise ValueError('관련성 이유와 활용할 관점(contribution)·답하지 못할 범위(not_covered)를 적으세요')
        out.append(item)
    if len(out)>6:raise ValueError('부분 후보별 partial_reviews 목록이 필요합니다')
    if len({x['id'] for x in out})!=len(out):raise ValueError('부분 검토 ID가 중복됐습니다')
    return sorted(out,key=lambda x:x['id'])


def validate_review(state, decisions, selected):
    if state['status']=='error':raise ValueError('부분 자료 검색 오류를 먼저 해결하세요. 자료 부재가 아닙니다')
    expected={r['id'] for rows in state['candidates'].values() for r in rows}
    missing=expected-{r['id'] for r in decisions}
    if missing:
        raise ValueError('미검토 후보 '+', '.join(sorted(missing))+': partial_reviews에 id·관련성·이유를 적고 관련 후보에는 contribution·not_covered를 추가하세요. 검토 전 웹 검색·렌더는 차단됩니다')
    if {r['id'] for r in decisions}!=expected:
        raise ValueError('부분 후보를 건너뛸 수 없습니다. 각 후보 ID의 partial_reviews에 관련성·이유·활용 범위와 한계를 적으세요')
    for row in decisions:
        if not row['relevant'] and row['id'] in selected:
            raise ValueError('관련 없다고 판단한 부분 자료는 선택하지 마세요')


def scope_markdown(decisions, records):
    used=[r for r in decisions if r['relevant']]
    if not used:return ''
    def escape(text):return re.sub(r'([\\`*{}\[\]()<>_!])',r'\\\1',text.replace('\n',' '))
    lines=['부분 자료의 활용 범위','']
    for row in used:
        lines.append('- '+escape(records[row['id']]['title'])+': '+escape(row['contribution'])
                     +' / 미충족 범위: '+escape(row['not_covered']))
    return '\n\n'+'\n'.join(lines)
