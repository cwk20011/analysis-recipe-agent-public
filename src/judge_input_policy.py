"""같은 원문으로 확인된 긴 글만 전체 입력 한도를 확장한다. 수록 승인이 아니다."""
from datetime import date
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

DEFAULT_LIMIT=40000
FULL_TEXT_LIMIT=80000


def validate_limit(value):
    if type(value) is not int or value not in (DEFAULT_LIMIT,FULL_TEXT_LIMIT):
        raise ValueError('심사 입력 한도는 확인된 40,000자 또는 80,000자여야 합니다.')
    return value


def input_limit(root,post):
    path=Path(root)/'config/full_text_inputs.json'
    if not path.exists():return DEFAULT_LIMIT
    policy=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(policy,dict) or type(policy.get('schema_version')) is not int or policy.get('schema_version')!=1 or not isinstance(policy.get('sources'),list):
        raise ValueError('긴 원문 입력 정책 형식을 확인하세요.')
    seen=set();selected=None
    for row in policy['sources']:
        if not isinstance(row,dict):raise ValueError('긴 원문 입력 항목은 객체여야 합니다.')
        pid=row.get('id')
        if not isinstance(pid,str) or not re.fullmatch('[0-9a-f]{12}',pid) or pid in seen:
            raise ValueError('긴 원문 입력 ID가 중복되거나 잘못됐습니다.')
        seen.add(pid)
        if row.get('max_chars')!=FULL_TEXT_LIMIT or type(row.get('max_chars')) is not int:
            raise ValueError('긴 원문의 입력 상한은 80,000자입니다.')
        if row.get('checked_by') not in {'codex','user'}:raise ValueError('긴 원문 확인 주체가 필요합니다.')
        if type(row.get('gemini_token_count',False)) is not bool:raise ValueError('토큰 계수 사용 여부는 참 또는 거짓이어야 합니다.')
        date.fromisoformat(row.get('checked_at',''))
        url=urlsplit(row.get('source_url',''))
        if url.scheme!='https' or not url.hostname or url.username or url.password:
            raise ValueError('공개 HTTPS 원문 주소가 필요합니다.')
        if not re.fullmatch('[0-9a-f]{64}',row.get('text_sha256','')):
            raise ValueError('긴 원문 본문 해시가 필요합니다.')
        if pid==post['id']:selected=row
    if selected is None:return DEFAULT_LIMIT
    if (selected['source_url']!=post.get('url') or
        selected['text_sha256']!=hashlib.sha256(post['text'].encode('utf-8')).hexdigest()):
        raise ValueError('전체 입력 확인 뒤 원문 주소 또는 본문이 바뀌었습니다.')
    return FULL_TEXT_LIMIT


def token_count_enabled(root,post):
    if input_limit(root,post)==DEFAULT_LIMIT:return False
    policy=json.loads((Path(root)/'config/full_text_inputs.json').read_text(encoding='utf-8'))
    return next(r.get('gemini_token_count',False) for r in policy['sources'] if r['id']==post['id'])
