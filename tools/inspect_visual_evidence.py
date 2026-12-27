"""무료 이미지 근거 점검. 원문/모델 판정/승인/정본을 덮어쓰지 않는다."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import sys
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import collect
from pipeline import Pipeline
from visual_evidence import (extract_visuals, save_manifest, manifest, record_asset, record_review,
                             load_context, public_url, MAX_ASSET_BYTES)


def backlog(root):
    p=Pipeline(root);posts=p.repo.raw()
    _,configs,catalog,protected,rows,_=p.repo.context([])
    registered={r['id'] for k in ('recipes','references') for r in catalog[k]}
    candidates=[];protected_count=0
    for pid,post in posts.items():
        if pid in registered:continue
        matching=[];other_passes=0
        for name in configs:
            vote=rows[name].get(pid,{})
            cond=vote.get('conditions',{})
            if (vote.get('error') or vote.get('scope',{}).get('status')!='in_scope'
                    or cond.get('numeric_result',{}).get('status')!='fail'):continue
            matching.append(name)
            other_passes+=sum(cond.get(k,{}).get('status')=='pass' for k in ('question','evidence_basis'))
        if not matching:continue
        if pid in protected:
            protected_count+=1
            continue
        candidates.append({'id':pid,'title':post['title'],'source_url':post['url'],'source':post['source'],
            'missing_numeric_judges':matching,'both_models_missing_numeric':len(matching)==len(configs),
            'other_passes':other_passes,'visual_state':load_context(root,post)['state']})
    candidates.sort(key=lambda r:(-r['other_passes'],-int(r['both_models_missing_numeric']),r['id']))
    return {'raw_count':len(posts),'registered_excluded':len(registered),'candidates':candidates,
            'protected_numeric_missing_count':protected_count,'paid_calls_executed':0,
            'notice':'정량 결과 fail 이력의 누락 점검 후보이며 최종 재판정·독립 정확도가 아니다.'}


def compare_source_text(cached,live):
    exact=bool(cached.strip()) and cached in live
    normalized=re.sub(r'\s+',' ',cached).strip()
    whitespace=bool(normalized) and normalized in re.sub(r'\s+',' ',live).strip()
    # Preserve every word/number/punctuation token; only whitespace next to punctuation can vary.
    def tokens(text):return '\x1f'+'\x1f'.join(re.findall(r'\w+|[^\w\s]',text))+'\x1f'
    token_match=bool(normalized) and tokens(cached) in tokens(live)
    return {'source_match':token_match,
            'comparison':('exact_inclusion' if exact else 'whitespace_inclusion' if whitespace else 'token_inclusion') if token_match else 'mismatch',
            'live_text_sha256':hashlib.sha256(live.encode('utf-8')).hexdigest()}


def scan(root,post_id):
    post=Pipeline(root).repo.raw()[post_id]
    if not public_url(post['url']):raise ValueError('공개 HTTPS 원문이 필요합니다.')
    response=collect.get(post['url'])
    if response is None:raise ValueError('현재 공개 원문에 접근하지 못했습니다.')
    soup=BeautifulSoup(response.text,'html.parser')
    node=soup.find('article') or soup.find('main') or soup.body
    if not node:raise ValueError('현재 본문을 찾지 못했습니다.')
    body=collect.html_to_text(str(node))
    compared=compare_source_text(post.get('text',''),body)
    visuals=extract_visuals(str(node),post['url'])
    save_manifest(root,post,visuals,source_match=compared['source_match'])
    result={'id':post_id,**compared,'images':len(visuals),
            'state':load_context(root,post)['state'],'paid_calls_executed':0}
    from local_files import write_text_atomically
    from visual_evidence import digest
    checks=Path(root)/'data/state/visual_evidence/source_checks'
    checks.mkdir(parents=True,exist_ok=True)
    write_text_atomically(checks/f'{post_id}.json',
            json.dumps({**result,'post_sha256':digest(post)},ensure_ascii=False,indent=2)+'\n')
    return result


def download_image(url):
    for _ in range(4):
        if not public_url(url):raise ValueError('공개 HTTPS 이미지 주소가 필요합니다.')
        if not collect.allowed(url):raise ValueError('이미지 접근이 robots 설정으로 제한됐습니다.')
        with requests.get(url,headers=collect.HEADERS,stream=True,timeout=(10,30),allow_redirects=False) as response:
            if response.is_redirect:
                url=urljoin(url,response.headers.get('Location',''));continue
            response.raise_for_status()
            length=response.headers.get('Content-Length','')
            if length.isdigit() and int(length)>MAX_ASSET_BYTES:
                raise ValueError(f'이미지 {length} bytes가 허용 크기 {MAX_ASSET_BYTES} bytes를 넘습니다.')
            chunks=[];size=0
            for chunk in response.iter_content(65536):
                size+=len(chunk)
                if size>MAX_ASSET_BYTES:
                    raise ValueError(f'이미지 스트림이 허용 크기 {MAX_ASSET_BYTES} bytes를 넘습니다.')
                chunks.append(chunk)
            return b''.join(chunks)
    raise ValueError('이미지 리다이렉트가 너무 많습니다.')


def inspect(root,post_id,index):
    post=Pipeline(root).repo.raw()[post_id];m=manifest(root,post)
    if not m or not 1<=index<=len(m['visuals']):raise ValueError('이미지 번호를 확인하세요.')
    asset=record_asset(root,post,index,download_image(m['visuals'][index-1]['url']))
    return {**asset,'id':post_id,'note':'반환된 로컬 이미지를 실제로 본 뒤 전사·해석을 따로 기록하세요.'}


def record_from_file(root,post_id,path):
    root=Path(root).resolve();path=Path(path).resolve()
    if not path.is_relative_to(root) or path.stat().st_size>128000:
        raise ValueError('확인 기록은 프로젝트 안의 작은 JSON 파일이어야 합니다.')
    post=Pipeline(root).repo.raw()[post_id]
    result=record_review(root,post,json.loads(path.read_text(encoding='utf-8')))
    return {'id':post_id,'state':result['state'],'visual_context_sha256':result['sha256'],'paid_calls_executed':0}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('backlog')
    for name in ('scan','inspect','record'):
        p=sub.add_parser(name);p.add_argument('--id',required=True)
        if name=='inspect':p.add_argument('--index',type=int,required=True)
        if name=='record':p.add_argument('--review',type=Path,required=True)
    args=parser.parse_args()
    try:
        if args.command=='backlog':result=backlog(ROOT)
        elif args.command=='scan':result=scan(ROOT,args.id)
        elif args.command=='inspect':result=inspect(ROOT,args.id,args.index)
        else:result=record_from_file(ROOT,args.id,args.review)
        print(json.dumps(result,ensure_ascii=True,indent=2))
    except (OSError,ValueError,KeyError,requests.RequestException) as error:
        print(json.dumps({'error':type(error).__name__,'message':str(error)},ensure_ascii=True),file=sys.stderr)
        raise SystemExit(2)
