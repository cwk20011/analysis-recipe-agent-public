"""정본의 유형별 범위와 검색 실패를 구분한다. 사람의 독립 평가를 대신하지 않는다."""
from collections import Counter
import csv
import json
from pathlib import Path


def read_records(path):
    path = Path(path)
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()] if path.exists() else []


def diagnose(catalog, types, cases, search):
    errors = catalog.get('_errors', {})
    coverage = {}
    for code, detail in sorted(types.items()):
        coverage[code] = {'name':detail['name'], **{kind: None if kind in errors else sum(
            code in set(row.get('question_types', [])) for row in catalog[kind]) for kind in ('recipes','references')}}
    queries = []
    for case in cases:
        result = search(case['query'], case.get('question_types'), 5)
        sources = result.get('sources', {})
        if any(sources.get(kind, {}).get('status') != 'ok' for kind in ('recipes','references')):
            queries.append({'query':case['query'], 'status':'search_error'})
            continue
        found = {kind:[r['id'] for r in sources[kind]['data']['results']] for kind in ('recipes','references')}
        expected = {kind:case.get(kind, []) for kind in ('recipes','references')}
        absent = [i for kind, ids in expected.items() for i in ids
                  if i not in {row['id'] for row in catalog[kind]}]
        missing = [i for kind, ids in expected.items() for i in ids if i not in found[kind]]
        forbidden = sorted(set(case.get('forbidden', [])) & set(found['recipes'] + found['references']))
        status = ('library_gap' if absent else 'retrieval_miss' if missing else 'off_topic' if forbidden
                  else 'expected_found' if any(expected.values()) else 'needs_relevance_review'
                  if any(found.values()) else 'unconfirmed_gap')
        queries.append({'query':case['query'], 'status':status, 'results':found,
                        'expected_missing':missing, 'not_in_library':absent, 'forbidden_found':forbidden})
    return {'catalog_counts':{kind:None if kind in errors else len(catalog[kind]) for kind in ('recipes','references')},
            'coverage_status':'incomplete' if errors else 'ok', 'coverage':coverage, 'queries':queries,
            'query_status_counts':dict(Counter(q['status'] for q in queries))}


def raw_inventory(root, names):
    raw = read_records(root / 'data/raw/posts.jsonl')
    seen = Counter(row['id'] for row in raw)
    latest = {name:{row['id']:row for row in read_records(root / f'data/judgments/{name}.jsonl')} for name in names}
    evaluated = {row['id'] for name in names for path in (root/'data/judgments').rglob(f'{name}.jsonl')
                 for row in read_records(path) if row.get('run_mode') == 'evaluation'}
    legacy = root / 'data/review/manual_scoring.csv'
    with legacy.open(encoding='utf-8-sig', newline='') as stream:
        protected = {r['id'] for r in csv.DictReader(stream) if r.get('id')}
    counts, pending_sources = Counter(), Counter()
    for row in {r['id']:r for r in raw}.values():
        votes = [latest[name].get(row['id']) for name in names]
        if row['id'] in protected:
            status = 'legacy_protected'
        elif row['id'] in evaluated:
            status = 'evaluation_record'
        elif any(v and v.get('error') for v in votes):
            status = 'judgment_error'
        elif any(v and (v.get('prompt_version') != 'judge_v4' or v.get('run_mode') != 'screen') for v in votes):
            status = 'historical_or_unknown_record'
        elif all(votes):
            status = 'both_screen_records'
        elif any(votes):
            status = 'partial_screen_record'
        else:
            status = 'not_attempted_by_active_judges'
            pending_sources[row.get('source', 'unknown')] += 1
        counts[status] += 1
    return {'raw_unique':len(seen), 'duplicate_ids':sum(n > 1 for n in seen.values()),
            'active_judges':names, 'status_counts':dict(counts), 'unattempted_by_source':dict(pending_sources),
            'notice':'심사 이력 존재를 집계한 것이며 현재 입력 해시나 판정 정확성을 검증한 수치가 아닙니다.'}
