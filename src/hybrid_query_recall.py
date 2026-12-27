"""Long-query experiment. Never imported by production search or the company package."""
import copy
import re
from hybrid_relevance import guarded_hybrid, _has_terms, CHECKS
from hybrid_scope import apply_scope
from retrieval_experiment import KINDS, explicit_match, fields_for_record, rrf

AI_CLASS = re.compile(r'\b(?:ai|llm|genai)\b|생성형|인공지능|언어\s*모델',re.I)


def recall_hybrid(records,pools,scores,signals,question,policy,question_types=None):
    # Apply final limits once, after adding verified task candidates. Do not let an
    # intermediate top-k hide the useful validation candidates below it.
    expanded=dict(policy,top_k_per_kind=len(records),max_partial_per_kind=len(records))
    out=guarded_hybrid(records,pools,scores,signals,question,expanded,question_types,mode='balanced')
    existing={row['id']:copy.deepcopy(row) for rows in out['results'].values() for row in rows}
    accepted={rid:row['evidence_guard'] for rid,row in existing.items()}
    sparse_ids={row['id'] for rows in pools['bm25'].values() for row in rows}
    tasks=signals.get('query_tasks',[])
    rejected={row['id']:row['reason'] for row in out['rejected']}
    for record in records:
        rid=record['id']
        primary=' '.join(v for k,v in fields_for_record(record) if k not in CHECKS)
        text=' '.join(v for k,v in fields_for_record(record))
        supported=[task for task in tasks if task in signals.get('task_matches',{}).get(rid,[])]
        if not explicit_match(record,question,question_types):reason='explicit_method_or_type_mismatch'
        elif not _has_terms(text,signals.get('hard_terms',[])):reason='named_term_not_supported'
        elif 'AI' in signals.get('broad_classes',[]) and not AI_CLASS.search(primary):reason='ai_class_not_supported'
        else:reason=None
        evidence=accepted.get(rid,{})
        methods=set(signals.get('method_concepts',[]))
        other_anchors=set(out['query_anchors'])-methods
        if (reason is None and not supported and methods and other_anchors
                and evidence.get('scope')=='topic_candidate'
                and not other_anchors.intersection(evidence.get('primary_anchors',[]))):
            reason='named_method_without_requested_topic'
        if reason:
            accepted.pop(rid,None);rejected[rid]=reason;continue
        if supported and rid in sparse_ids:
            # The adapter derives these from actual production matches, whose
            # predicates check both the question and curated source evidence.
            accepted[rid]={**accepted.get(rid,{}),'scope':'validation_candidate',
                'supported_tasks':supported,
                'scope_limit':'검증 절차의 부분 활용 후보다. 질문 전체의 답이나 현재 데이터의 검증 결과가 아니다.'}
            rejected.pop(rid,None)
    results={kind:[] for kind in KINDS}
    for kind in KINDS:
        merged=rrf(pools['bm25'][kind],pools['embedding'][kind],limit=len(records),k=policy['rrf_k'])
        # Preserve the original field-aware ranks for existing candidates. A
        # high similarity in an incidental caution must not rank a topic.
        merged=[existing.get(row['id'],row) for row in merged if row['id'] in accepted]
        def order(row):
            evidence=accepted[row['id']]
            priority=min((tasks.index(t) for t in evidence.get('supported_tasks',[])),default=len(tasks))
            return (evidence['scope']!='topic_candidate',priority,-row['score'],row['id'])
        merged.sort(key=order)
        # Reserve existing partial allowance for verified query-task matches;
        # otherwise five generic topics can silently hide all useful checks.
        reserved=[row for row in merged if accepted[row['id']].get('supported_tasks')]
        selected=reserved[:min(policy['max_partial_per_kind'],policy['top_k_per_kind'])]
        selected_ids={row['id'] for row in selected}
        partial=len(selected)
        for row in merged:
            if len(selected)>=policy['top_k_per_kind']:break
            if row['id'] in selected_ids:continue
            evidence=accepted[row['id']]
            if evidence['scope']=='validation_candidate':
                if partial>=policy['max_partial_per_kind']:continue
                partial+=1
            selected.append(row)
        results[kind]=[dict(row,evidence_guard=accepted[row['id']]) for row in sorted(selected,key=order)]
    scoped=apply_scope(question,results)
    return {**scoped,'rejected':[{'id':rid,'reason':reason} for rid,reason in sorted(rejected.items())],
            'query_anchors':out['query_anchors'],'hard_terms':signals.get('hard_terms',[]),
            'notice':'실험 후보다. 작업 근거로 보존한 검증 자료도 활용 범위·한계·출처를 확인해야 한다.'}
