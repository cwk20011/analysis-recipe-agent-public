"""기존 ID·본문을 바꾸지 않고 운영 심사의 중복 원문만 구분한다."""
from datetime import date
import hashlib
import json
from urllib.parse import urlsplit


def source_representatives(posts, known_ids, aliases=None):
    aliases=[] if aliases is None else aliases
    if not isinstance(aliases,list):raise ValueError('확인된 원문 대응표는 목록이어야 합니다.')
    parents={i:i for i in posts}
    def find(i):
        while parents[i]!=i:
            parents[i]=parents[parents[i]];i=parents[i]
        return i
    def union(a,b):parents[find(a)]=find(b)
    groups={}
    for i,p in posts.items():
        fields=[p.get(k,'') for k in ('source','title','text')]
        if not all(isinstance(v,str) and v.strip() for v in fields):continue
        key=(fields[0], ' '.join(fields[1].split()).casefold(),
             hashlib.sha256(' '.join(fields[2].split()).encode()).hexdigest())
        if key in groups:union(i,groups[key])
        else:groups[key]=i
    seen=set();preferred=set()
    for row in aliases:
        alias=row.get('alias');primary=row.get('primary')
        if not alias or not primary or alias==primary or alias in seen:
            raise ValueError('중복되거나 유효하지 않은 원문 대응 ID입니다.')
        seen.add(alias);preferred.add(primary)
        if alias not in posts:continue
        if primary not in posts:raise ValueError('대응표의 대표 원문이 없습니다.')
        if row.get('checked_by') not in {'codex','user'}:raise ValueError('원문 대응 확인 주체가 필요합니다.')
        date.fromisoformat(row.get('checked_at',''))
        for side,pid in [('alias',alias),('primary',primary)]:
            p=posts[pid]
            if (p.get('url')!=row.get(side+'_url') or hashlib.sha256(p.get('text','').encode()).hexdigest()!=row.get(side+'_text_sha256')):
                raise ValueError('대응표 확인 뒤 원문 URL 또는 본문이 변경됐습니다.')
        urls=[urlsplit(row.get(k,'')) for k in ('alias_url','primary_url','canonical_url')]
        if any(u.scheme!='https' or not u.hostname or u.username or u.password for u in urls) or len({u.hostname for u in urls})!=1:
            raise ValueError('동일 공개 출처의 HTTPS 원문 대응만 허용합니다.')
        if row['canonical_url'].rstrip('/')!=row['primary_url'].rstrip('/'):
            raise ValueError('확인한 정본 URL과 대표 원문이 다릅니다.')
        a,b=posts[alias],posts[primary]
        if a.get('source')!=b.get('source') or a.get('title')!=b.get('title'):
            raise ValueError('다른 출처나 제목은 원문 대응표로 합치지 않습니다.')
        union(alias,primary)
    if seen & preferred:raise ValueError('원문 대응표의 연쇄 연결은 별도 검토가 필요합니다.')
    members={}
    for i in posts:members.setdefault(find(i),[]).append(i)
    result={}
    for ids in members.values():
        known=set(ids)&set(known_ids); explicit=set(ids)&preferred
        representative=min(known or explicit or set(ids))
        result.update({i:representative for i in ids})
    return result


def source_keys(posts,aliases=None):
    representatives=source_representatives(posts,set(),aliases)
    result={}
    for i,representative in representatives.items():
        p=posts[representative]
        data=[p.get('source',''),' '.join(p.get('title','').split()).casefold(),
              ' '.join(p.get('text','').split())]
        result[i]=hashlib.sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest()
    return result
