"""Offline retrieval experiment helpers. Never imported by the production search path."""
from __future__ import annotations
import hashlib
import json
import math
import re
import statistics

from search_constraints import explicit_match, fields_for_record

KINDS=('recipes','references')


def freeze_digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def chunks_for_record(record,max_chars=320):
    if max_chars<24:raise ValueError('chunk budget too small')
    chunks=[]
    for field,text in fields_for_record(record):
        title=record.get('title','')[:min(72,max_chars//4)]
        prefix='' if field=='title' else title+'\n'
        budget=max_chars-len(prefix)
        for offset in range(0,len(text),budget):
            chunks.append({'record_id':record['id'],'kind':record.get('kind'),'field':field,
                'text':prefix+text[offset:offset+budget]})
    return chunks


def unit(vector):
    values=[float(v) for v in vector]
    if not values or not all(math.isfinite(v) for v in values):raise ValueError('invalid vector')
    norm=math.sqrt(sum(v*v for v in values))
    if not math.isfinite(norm):raise ValueError('vector overflow')
    return [v/norm for v in values] if norm else values


def dense_rank(records,chunks,vectors,query_vector,question,question_types=None,min_similarity=.35,limit=5,enforce_constraints=True):
    if len(chunks)!=len(vectors):raise ValueError('chunk/vector count mismatch')
    q=unit(query_vector)
    lookup={r['id']:r for r in records}
    if len(lookup)!=len(records):raise ValueError('duplicate record id')
    best={}
    for index,(chunk,vector) in enumerate(zip(chunks,vectors)):
        v=unit(vector)
        if len(v)!=len(q):raise ValueError('vector dimension mismatch')
        rid=chunk['record_id']
        if rid not in lookup:raise ValueError('unknown chunk record')
        codes=question_types or re.findall(r'\b[AD]\d{2}\b',question,re.I)
        if codes and not {c.upper() for c in codes}.intersection(lookup[rid].get('question_types',[])):continue
        if enforce_constraints and not explicit_match(lookup[rid],question,question_types):continue
        score=sum(a*b for a,b in zip(v,q))
        if score<min_similarity:continue
        if rid not in best or score>best[rid]['score']:
            best[rid]={'id':rid,'score':score,'matched_field':chunk.get('field'),
                       'excerpt':chunk.get('text','')[:320],'chunk_index':index}
    ranked={kind:[] for kind in KINDS}
    for rid,row in best.items():ranked[lookup[rid]['kind']].append(row)
    return {kind:sorted(rows,key=lambda r:(-r['score'],r['id']))[:limit] for kind,rows in ranked.items()}


def rrf(bm25,dense,limit=5,k=60):
    if k<=0:raise ValueError('RRF k must be positive')
    merged={}
    for label,rows in (('bm25',bm25),('embedding',dense)):
        seen=set()
        for row in rows:
            rid=row['id']
            if rid in seen:continue
            seen.add(rid)
            position=len(seen)
            target=merged.setdefault(rid,{'id':rid,'score':0})
            target['score']+=1/(k+position)
            target[label+'_rank']=position
    return sorted(merged.values(),key=lambda r:(-r['score'],r['id']))[:limit]


def score_case(case,ranked):
    if set(ranked)!=set(KINDS):raise ValueError('both library kinds required')
    found=[];positions={}
    for kind,rows in ranked.items():
        ids=[r['id'] for r in rows]
        if len(ids)!=len(set(ids)):raise ValueError('duplicate ranked source')
        for rank,rid in enumerate(ids,1):found.append(rid);positions[rid]=rank
    if len(found)!=len(set(found)):raise ValueError('cross-kind duplicate source')
    targets=case.get('targets',{})
    if case.get('expected_empty') and targets:raise ValueError('negative case has targets')
    if any(v not in (1,2) for v in targets.values()):raise ValueError('invalid provisional grade')
    hits=set(found)&set(targets)
    known=set(targets)|set(case.get('forbidden',[]))
    return {'target_hit':bool(hits) if targets else None,
        'target_recall':len(hits)/len(targets) if targets else None,
        'mrr':max((1/positions[r] for r in hits),default=0) if targets else None,
        'target_ids_found':sorted(hits),'direct_targets_found':sorted(r for r in hits if targets[r]==2),
        'partial_targets_found':sorted(r for r in hits if targets[r]==1),
        'forbidden_found':sorted(set(found)&set(case.get('forbidden',[]))),
        'negative_failed':bool(found) if case.get('expected_empty') else None,
        'unjudged_ids':[r for r in found if r not in known] if not case.get('expected_empty') else [],
        'returned_count':len(found)}


def evaluate(cases,runs):
    if not cases or not runs:raise ValueError('empty evaluation')
    lookup={c['id']:c for c in cases}
    if len(lookup)!=len(cases):raise ValueError('duplicate case id')
    summaries={};seen=set()
    for run in runs:
        if run['case_id'] not in lookup:raise ValueError('unknown query')
        key=(run['case_id'],run['engine'],run['variant'],run.get('policy','current'))
        if key in seen:raise ValueError('duplicate query run')
        seen.add(key)
        metrics=score_case(lookup[run['case_id']],run['results'])
        run['metrics']=metrics
        summaries.setdefault((run['engine'],run['variant'],run.get('policy','current')),[]).append(run)
    out=[]
    for (engine,variant,policy),group in sorted(summaries.items()):
        if {r['case_id'] for r in group}!=set(lookup):raise ValueError('incomplete paired query set')
        labeled=[r['metrics'] for r in group if r['metrics']['target_recall'] is not None]
        negatives=[r['metrics'] for r in group if r['metrics']['negative_failed'] is not None]
        times=sorted(r['elapsed_ms'] for r in group)
        out.append({'engine':engine,'variant':variant,'policy':policy,'query_count':len(group),'target_queries':len(labeled),
            'target_hits':sum(m['target_hit'] for m in labeled),
            'mean_target_recall':statistics.mean(m['target_recall'] for m in labeled) if labeled else None,
            'mean_target_mrr':statistics.mean(m['mrr'] for m in labeled) if labeled else None,
            'negative_queries':len(negatives),'negative_failures':sum(m['negative_failed'] for m in negatives),
            'forbidden_hits':sum(len(r['metrics']['forbidden_found']) for r in group),
            'unjudged_returned':sum(len(r['metrics']['unjudged_ids']) for r in group),
            'p50_ms':statistics.median(times),'p95_ms':times[math.ceil(.95*len(times))-1]})
    return out
