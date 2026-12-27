"""검토 기록의 입력 일관성을 검사한다. 의미 판단·사람 승인·모델 합의를 대신하지 않는다."""
from datetime import date
import hashlib
import json
from pathlib import Path

from measurements import parse_review_measurements, scan_measurements as _numbers
from recipe_approvals import recipe_sha256


def validate_review(post,draft,review,*,visual_context=None):
    if post.get('id')!=draft.get('id') or review.get('id')!=post.get('id'):
        raise ValueError('검토·원문·초안 ID가 다릅니다.')
    url=post.get('url')
    if not isinstance(url,str) or not url.startswith('https://') or any(
        u!=url for u in (draft.get('source_url'),review.get('source_url'),review.get('source_check',{}).get('url'))):
        raise ValueError('검토·원문·초안의 출처가 다릅니다.')
    if review.get('raw_text_sha256')!=hashlib.sha256(post['text'].encode('utf-8')).hexdigest():
        raise ValueError('검토 이후 원문이 바뀌었습니다.')
    if review.get('recipe_sha256')!=recipe_sha256(draft):
        raise ValueError('검토 이후 초안이 바뀌었습니다.')
    date.fromisoformat(review.get('checked_at',''))
    if not isinstance(review.get('checked_by'),str) or not review['checked_by'].strip():
        raise ValueError('실제 검토 주체를 기록하세요.')
    if review['source_check'].get('method')!='live_source_read' or not review['source_check'].get('note','').strip():
        raise ValueError('현재 원문을 읽은 확인 기록이 필요합니다.')
    if review.get('design') not in {'observational_association','reported_experiment','reported_experiment_and_aggregate','method_validation'}:
        raise ValueError('관찰·실험·집계 결과의 구분이 필요합니다.')
    if not isinstance(review.get('limitations'),list) or not review['limitations'] or not all(
        isinstance(x,str) and x.strip() for x in review['limitations']):
        raise ValueError('원문의 한계를 기록하세요.')
    claims=review.get('claims',[])
    if len(claims)!=len(draft['evidence']) or sorted(c['index'] for c in claims)!=list(range(len(draft['evidence']))):
        raise ValueError('모든 결과에 중복 없는 수치 근거가 필요합니다.')
    for claim in claims:
        source_text=post['text']
        source_kind=claim.get('source_kind','body')
        if source_kind=='image':
            if (not visual_context or visual_context.get('state')!='reviewed'
                    or review.get('visual_context_sha256')!=visual_context['sha256']):
                raise ValueError('이미지 원문 근거의 확인 판본이 다릅니다.')
            image=next((x for x in visual_context['images'] if x['index']==claim.get('image_index')),None)
            if not image or image['kind'] not in {'reported_result','method_validation'}:
                raise ValueError('확인한 실측/방법 검증 이미지 결과가 아닙니다.')
            source_text=image['transcription']
        elif source_kind!='body':
            raise ValueError('알 수 없는 근거 종류입니다.')
        start,end=claim['start'],claim['end']
        if type(start)!=int or type(end)!=int or not 0<=start<end<=len(source_text):
            raise ValueError('원문 근거 위치가 올바르지 않습니다.')
        if not isinstance(claim.get('interpretation'),str) or not claim['interpretation'].strip():
            raise ValueError('수치 해석과 원문의 범위를 기록하세요.')
        reviewed_numbers=parse_review_measurements(claim.get('numbers'))
        source_numbers=_numbers(source_text,start,end)
        claim_numbers=_numbers(draft['evidence'][claim['index']]['claim'])
        # 기존 숫자만 있는 기록은 허용하되, 초안과 원문의 단위는 항상 비교한다.
        matching_record = all(
            any(reviewed.matches_record(measure) for measure in claim_numbers) for reviewed in reviewed_numbers
        ) and all(
            any(reviewed.matches_record(measure) for reviewed in reviewed_numbers) for measure in claim_numbers
        )
        remaining=iter(source_numbers)
        if not claim_numbers or not matching_record or not all(
                any(source==measure for source in remaining) for measure in claim_numbers):
            raise ValueError('초안 결과의 수치·부호·단위·순서는 지정한 원문과 일치해야 합니다.')


def load_reviewed_batch(root,manifest,posts):
    root=Path(root).resolve()
    manifest=Path(manifest).resolve()
    if not manifest.is_relative_to(root):raise ValueError('검토 기록은 프로젝트 안에 두세요.')
    rows=json.loads(manifest.read_text(encoding='utf-8-sig'))['reviews']
    if not isinstance(rows,list) or not 1<=len(rows)<=20:raise ValueError('한 번에 1~20편을 검토합니다.')
    drafts={}
    for row in rows:
        post_id=row['id']
        if post_id in drafts or post_id not in posts:raise ValueError('중복 ID 또는 원문 누락')
        relative=Path(row['draft'])
        path=(root/relative).resolve()
        if relative.is_absolute() or '..' in relative.parts or not path.is_relative_to(root):raise ValueError('초안 경로 이탈')
        draft=json.loads(path.read_text(encoding='utf-8-sig'))
        visual=None
        if any(c.get('source_kind')=='image' for c in row.get('claims',[])):
            from visual_evidence import load_context
            visual=load_context(root,posts[post_id])
        validate_review(posts[post_id],draft,row,visual_context=visual)
        drafts[post_id]={'path':path,'recipe_sha256':row['recipe_sha256']}
    return drafts
