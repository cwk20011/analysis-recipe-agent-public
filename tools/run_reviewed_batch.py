"""검토 기록 검사→기존 합의 수록→전체 웹 생성. 유료 호출·사이트 배포는 하지 않는다."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from pipeline import Pipeline
from recipe_review import load_reviewed_batch


def run(manifest,run_id,*,execute=False,resume=False,root=ROOT):
    pipeline=Pipeline(root)
    reviewed=load_reviewed_batch(root,manifest,pipeline.repo.raw())
    drafts={i:r['path'] for i,r in reviewed.items()}
    hashes={i:r['recipe_sha256'] for i,r in reviewed.items()}
    plan=pipeline.plan(list(drafts))
    if any(j['status'] not in {'awaiting_recipe','registered'} for j in plan['jobs'].values()):
        raise ValueError('현재 입력의 합의 후보 또는 이미 같은 초안으로 수록된 글만 처리합니다.')
    if not execute:return {'status':'review_validated_no_registration','plan':plan}
    return pipeline.execute(run_id,list(drafts),resume=resume,drafts=drafts,evidence_checked=True,draft_hashes=hashes)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest',required=True,type=Path)
    p.add_argument('--run-id',required=True)
    p.add_argument('--execute',action='store_true')
    p.add_argument('--resume',action='store_true')
    a=p.parse_args()
    r=run(a.manifest,a.run_id,execute=a.execute,resume=a.resume)
    print(json.dumps(r,ensure_ascii=True,indent=2))
    raise SystemExit(1 if r['status']=='failed' else 0)
