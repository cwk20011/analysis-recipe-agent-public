"""Experimental evidence guard. Not imported by production, web, MCP or company ZIP."""
from collections import Counter
import math
import re
from retrieval_experiment import KINDS, explicit_match, fields_for_record, rrf, unit

PRIMARY={'title','case_summary','summary','approach','evidence','when_to_use'}
CHECKS={'validation','cautions','limitations'}


def prepare_fields(chunks,vectors,records):
    ids=[r['id'] for r in records]
    if len(set(ids))!=len(ids) or len(chunks)!=len(vectors):raise ValueError('duplicate ID or chunk count mismatch')
    rows=[];dimension=None
    for chunk,vec in zip(chunks,vectors):
        if chunk['record_id'] not in ids:raise ValueError('unknown chunk record')
        normalized=unit(vec)
        if dimension is not None and len(normalized)!=dimension:raise ValueError('dimension mismatch')
        dimension=len(normalized)
        rows.append((chunk['record_id'],chunk.get('field'),normalized))
    return {'record_ids':ids,'rows':rows,'dimension':dimension}


def field_similarities(prepared,query_vector):
    q=unit(query_vector)
    if prepared['dimension'] is not None and len(q)!=prepared['dimension']:raise ValueError('dimension mismatch')
    scores={rid:{'primary':None,'checks':None} for rid in prepared['record_ids']}
    for rid,field,v in prepared['rows']:
        key='primary' if field in PRIMARY else 'checks' if field in CHECKS else None
        if key is None:continue
        score=sum(a*b for a,b in zip(q,v))
        if scores[rid][key] is None or score>scores[rid][key]:scores[rid][key]=score
    return scores


def _has_terms(text,terms):
    text=re.sub('[–—]','-',text).casefold()
    return all(re.search(r'(?<![a-z0-9])'+re.escape(re.sub('[–—]','-',term).casefold())+r'(?![a-z0-9])',text) for term in terms)


def guarded_hybrid(records,pools,scores,signals,question,policy,question_types=None,mode='strict'):
    lookup={r['id']:r for r in records}
    if mode not in ('strict','balanced'):raise ValueError('unknown evidence mode')
    if len(lookup)!=len(records) or not records:raise ValueError('empty or duplicate records')
    for key in ('primary_min_cosine','checks_min_cosine','max_concept_document_fraction','minimum_anchor_coverage'):
        value=policy[key]
        if isinstance(value,bool) or not math.isfinite(value) or not 0<value<=1:raise ValueError('invalid policy fraction')
    for key in ('minimum_check_concepts','max_partial_per_kind','top_k_per_kind','rrf_k'):
        if isinstance(policy[key],bool) or not isinstance(policy[key],int) or policy[key]<1:raise ValueError('invalid policy count')
    if set(pools)!={'bm25','embedding'}:raise ValueError('both engine pools required')
    for name in ('primary_concepts','check_concepts'):
        if set(signals[name])!=set(lookup):raise ValueError('concept records mismatch')
    if set(scores)!=set(lookup):raise ValueError('score records mismatch')
    for row in scores.values():
        if any(v is not None and (isinstance(v,bool) or not math.isfinite(v) or not -1.00001<=v<=1.00001) for v in row.values()):
            raise ValueError('invalid similarity')
    for engine in pools.values():
        if set(engine)!=set(KINDS):raise ValueError('both kinds required')
        for kind,rows in engine.items():
            if any(r['id'] not in lookup or lookup[r['id']]['kind']!=kind for r in rows):raise ValueError('unknown candidate or wrong kind')
    df=Counter();primary_df=Counter();check_df=Counter()
    for rid in lookup:
        pset=set(signals['primary_concepts'][rid]);cset=set(signals['check_concepts'][rid])
        df.update(pset|cset);primary_df.update(pset);check_df.update(cset)
    query=set(signals['query_concepts'])
    anchors=sorted(t for t in query if 0<primary_df[t]<=len(records)*policy['max_concept_document_fraction']
                   or (signals.get('asks_checks') is True and check_df[t]>0))
    weights={t:math.log(1+(len(records)-df[t]+.5)/(df[t]+.5)) for t in anchors}
    total=sum(weights.values())
    coverage=lambda hits:sum(weights[t] for t in hits)/total if total else 0.
    sparse={row['id']:row for rows in pools['bm25'].values() for row in rows}
    dense_ids={row['id'] for rows in pools['embedding'].values() for row in rows}
    accepted={};rejected=[]
    for rid in sorted(set(sparse)|dense_ids):
        r=lookup[rid];primary=' '.join(v for k,v in fields_for_record(r) if k not in CHECKS)
        checks=' '.join(v for k,v in fields_for_record(r) if k in CHECKS)
        p=sorted(set(anchors)&set(signals['primary_concepts'][rid]));c=sorted(set(anchors)&set(signals['check_concepts'][rid]))
        sim=scores[rid];sparse_kind=sparse.get(rid,{}).get('search_match',{}).get('kind')
        named=signals.get('hard_terms',[])
        if not explicit_match(r,question,question_types):reason='explicit_method_or_type_mismatch'
        elif p and (mode=='balanced' or coverage(p)>=policy['minimum_anchor_coverage']) and _has_terms(primary,named) and (
                sparse_kind=='topic' or (sim['primary'] is not None and sim['primary']>=policy['primary_min_cosine'])):
            accepted[rid]={'scope':'topic_candidate','primary_anchors':p,'check_anchors':c,
                'anchor_coverage':coverage(p),'primary_similarity':sim['primary'],'check_similarity':sim['checks']}
            continue
        elif signals.get('asks_checks') is True and len(c)>=policy['minimum_check_concepts'] and coverage(c)>=policy['minimum_anchor_coverage'] and _has_terms(primary+' '+checks,named) and (
                sparse_kind=='validation' or (sim['checks'] is not None and sim['checks']>=policy['checks_min_cosine'])):
            accepted[rid]={'scope':'validation_candidate','primary_anchors':p,'check_anchors':c,
                'anchor_coverage':coverage(c),'primary_similarity':sim['primary'],'check_similarity':sim['checks']}
            continue
        elif named and not _has_terms(primary+' '+checks,named):reason='named_term_not_supported'
        elif not anchors:reason='no_distinctive_query_anchor'
        else:reason='insufficient_primary_or_check_evidence'
        rejected.append({'id':rid,'reason':reason})
    results={k:[] for k in KINDS}
    for kind in KINDS:
        b=[row for row in pools['bm25'][kind] if row['id'] in accepted]
        d=[row for row in pools['embedding'][kind] if row['id'] in accepted]
        # Rank by the field supporting the scope; an incidental high caution cannot rank a topic.
        d=sorted(d,key=lambda row:(accepted[row['id']]['scope']!='topic_candidate',
            -((accepted[row['id']]['primary_similarity'] if accepted[row['id']]['scope']=='topic_candidate' else accepted[row['id']]['check_similarity']) or 0),row['id']))
        merged=rrf(b,d,limit=len(records),k=policy['rrf_k'])
        merged.sort(key=lambda row:(accepted[row['id']]['scope']!='topic_candidate',-row['score'],row['id']))
        partial=0
        for row in merged:
            evidence=accepted[row['id']]
            if evidence['scope']=='validation_candidate':
                if partial>=policy['max_partial_per_kind']:continue
                partial+=1
            results[kind].append(dict(row,evidence_guard=evidence))
            if len(results[kind])>=policy['top_k_per_kind']:break
    return {'results':results,'mode':mode,'query_anchors':anchors,'hard_terms':signals.get('hard_terms',[]),
            'rejected':rejected,'notice':'규칙으로 좁힌 후보이며 관련성의 사실 판정이나 확률이 아니다. 검증 참고 후보는 질문 전체의 근거가 아니다.'}
