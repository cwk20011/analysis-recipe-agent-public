"""미심사 원문의 별도 판본 체인. 수집 원본과 옛 판정은 변경하지 않는다."""
from datetime import datetime,timedelta,timezone
import hashlib,json,sqlite3
from pathlib import Path
from contextlib import closing
from library_audit import read_records

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def load_posts(root):
    root=Path(root);records=read_records(root/'data/raw/posts.jsonl')
    posts={r['id']:r for r in records}
    if len(posts)!=len(records):raise ValueError('원문 ID가 중복됐습니다.')
    path=root/'data/raw/revisions.jsonl'
    if not path.exists():return posts
    for row in read_records(path):
        pid=row.get('id');old=posts.get(pid);new=row.get('record')
        if not old or not isinstance(new,dict) or row.get('previous_sha256')!=digest(old):
            raise ValueError('원문 판본 체인이 다릅니다.')
        if row.get('record_sha256')!=digest(new) or row.get('source_url')!=old['url']:
            raise ValueError('새 원문 판본 해시/출처가 다릅니다.')
        if {k:v for k,v in old.items() if k not in ('text','visuals')}!={k:v for k,v in new.items() if k not in ('text','visuals')}:
            raise ValueError('원문 ID·제목·URL·소스를 판본으로 변경하지 않습니다.')
        sha=row.get('snapshot_sha256','')
        if len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha) or row.get('checked_by')!='codex' or not row.get('reason'):
            raise ValueError('원문 판본 확인 기록이 필요합니다.')
        snapshot=root/'data/raw/source_snapshots'/f'{sha}.html'
        if not snapshot.resolve().is_relative_to((root/'data/raw/source_snapshots').resolve()) or hashlib.sha256(snapshot.read_bytes()).hexdigest()!=sha:
            raise ValueError('확인한 원문 스냅샷이 바뀌었습니다.')
        posts[pid]=new
    return posts

def record_revision(root,post_id,html,source_url,reason):
    """직접 확보/확인한 HTML만 기록한다. 네트워크/모델 호출은 하지 않는다."""
    from pipeline import Pipeline
    import collect
    from bs4 import BeautifulSoup
    from visual_evidence import extract_visuals,save_manifest,public_url
    from local_files import write_text_atomically
    root=Path(root).resolve();folder=root/'data/raw'
    if not isinstance(html,str) or not 0<len(html.encode())<=2*1024*1024 or not isinstance(reason,str) or not reason.strip():
        raise ValueError('작은 실제 HTML과 확인 사유가 필요합니다.')
    lock=folder/'.revision.lock'
    with lock.open('x',encoding='utf-8') as stream:stream.write(post_id)
    try:
        p=Pipeline(root);posts=load_posts(root);old=posts[post_id]
        if source_url!=old['url'] or not public_url(source_url):raise ValueError('동일한 공개 원문 URL이 필요합니다.')
        alias_file=root/'config/source_aliases.json'
        aliases=json.loads(alias_file.read_text(encoding='utf-8')).get('aliases',[]) if alias_file.exists() else []
        if any(post_id in (row.get('alias'),row.get('primary')) for row in aliases):
            raise ValueError('정본 대응표에 고정된 원문은 판본 변경 전 별도 확인이 필요합니다.')
        from source_identity import source_keys
        identities=source_keys(posts)
        peers={pid for pid in posts if identities[pid]==identities[post_id] or posts[pid]['url'].rstrip('/')==source_url.rstrip('/')}
        peer_urls={posts[pid]['url'].rstrip('/') for pid in peers}
        _,_,catalog,protected,_,_=p.repo.context([])
        if peers & protected or any(x['id'] in peers for k in ('recipes','references') for x in catalog[k]):
            raise ValueError('보호 표본·수록 글은 새 판본 심사로 바꾸지 않습니다.')
        for path in (root/'data/judgments').rglob('*.jsonl'):
            if any(x.get('id') in peers or x.get('url','').rstrip('/') in peer_urls for x in read_records(path)):
                raise ValueError('기존 모델 심사 이력이 있어 새 판본을 등록하지 않습니다.')
        for relative,table in [('data/state/operations/followup.sqlite3','worker'),('data/state/pipeline/state.sqlite3','writer')]:
            dbpath=root/relative
            if dbpath.exists():
                with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
                    if db.execute('SELECT 1 FROM '+table+' LIMIT 1').fetchone():raise ValueError('기존 작업자가 실행 중입니다.')
                    if table=='writer':
                        for (payload,) in db.execute('SELECT payload FROM runs WHERE id IN (SELECT DISTINCT run_id FROM calls)'):
                            run=json.loads(payload)
                            if peers & set(run.get('request',{}).get('ids',[])) or peers & set(run.get('jobs',{})):
                                raise ValueError('이 원문/중복 원문의 이전 호출 의도가 있어 새 심사로 바꾸지 않습니다.')
        budget=root/'data/state/operations/budget.sqlite3'
        if budget.exists():
            with closing(sqlite3.connect(budget.as_uri()+'?mode=ro',uri=True)) as db:
                if any(owner in peers or identity==identities[post_id] for identity,owner in db.execute('SELECT identity,post_id FROM source_owners')):
                    raise ValueError('기존 비용 소유 이력이 있어 새 판본을 등록하지 않습니다.')
        soup=BeautifulSoup(html,'html.parser');node=soup.find('article') or soup.find('main') or soup.body
        if node is None:raise ValueError('실제 본문을 찾을 수 없습니다.')
        text=collect.html_to_text(str(node));visuals=extract_visuals(str(node),source_url)
        if len(text.strip())<20:raise ValueError('본문이 너무 짧습니다.')
        new={**old,'text':text,'visuals':visuals}
        if digest(new)==digest(old):raise ValueError('변경 없는 판본입니다.')
        sha=hashlib.sha256(html.encode()).hexdigest();snapshots=folder/'source_snapshots';snapshots.mkdir(exist_ok=True)
        snapshot=snapshots/f'{sha}.html'
        if snapshot.exists() and snapshot.read_bytes()!=html.encode():raise ValueError('기존 스냅샷이 다릅니다.')
        if not snapshot.exists():snapshot.write_bytes(html.encode())
        row={'id':post_id,'source_url':source_url,'previous_sha256':digest(old),'record':new,'record_sha256':digest(new),
             'snapshot_sha256':sha,'checked_by':'codex','checked_at':datetime.now(timezone(timedelta(hours=9))).isoformat(),
             'reason':reason.strip()}
        path=folder/'revisions.jsonl';previous=path.read_text(encoding='utf-8') if path.exists() else ''
        write_text_atomically(path,previous+json.dumps(row,ensure_ascii=False)+'\n')
        save_manifest(root,new,visuals,source_match=True)
        return {k:v for k,v in row.items() if k!='record'}|{'active_post_sha256':digest(load_posts(root)[post_id])}
    finally:lock.unlink()
