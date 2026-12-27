"""처리 계획·실행·재개·상태 조회. 기본 계획은 유료 호출이나 파일 수록을 하지 않는다."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from pipeline import Pipeline


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    plan=sub.add_parser('plan');plan.add_argument('--ids',nargs='+',required=True)
    for name in ('run','resume'):
        item=sub.add_parser(name)
        item.add_argument('--run-id',required=True)
        item.add_argument('--ids',nargs='+')
        item.add_argument('--collect-days',type=int)
        item.add_argument('--max-items',type=int,default=20)
        item.add_argument('--allow-paid',action='store_true',help='사용자가 비용·공개 본문 전송을 승인한 경우에만 지정')
        item.add_argument('--max-calls',type=int,default=0)
        item.add_argument('--draft',type=Path,action='append',default=[])
        item.add_argument('--evidence-checked',action='store_true',help='초안과 원문 근거를 실제 확인한 운영자의 기록')
    status=sub.add_parser('status');status.add_argument('--run-id',required=True)
    deployed=sub.add_parser('record-deployment')
    for name in ('run-id','artifact-sha256','deployment-id','url'):deployed.add_argument('--'+name,required=True)
    recover=sub.add_parser('recover');recover.add_argument('--run-id',required=True)
    recover.add_argument('--confirm-worker-stopped',action='store_true')
    args=parser.parse_args();pipeline=Pipeline(ROOT)
    try:
        if pipeline.repo.public_release and args.command in {'run','resume'} and args.evidence_checked:
            raise ValueError('공개판 수록에는 원문 검토 기록을 tools/run_reviewed_batch.py로 전달하세요.')
        if args.command in {'run','resume'} and args.allow_paid:
            import judge
            judge.load_dotenv()
            configs=pipeline.repo.config().values()
            required=(cfg.get('api_key_env') for cfg in configs if cfg['provider']=='openai_compat') if pipeline.repo.public_release else (
                cfg['api_key_env'] for cfg in configs)
            missing=[name for name in required if name and not os.environ.get(name)]
            if missing:raise ValueError('필수 API 환경변수가 없습니다: '+', '.join(missing))
        if args.command=='plan':result=pipeline.plan(args.ids)
        elif args.command=='status':result=pipeline.status(args.run_id)
        elif args.command=='record-deployment':
            result=pipeline.confirm_deployment(args.run_id,args.artifact_sha256,args.deployment_id,args.url)
        elif args.command=='recover':
            pipeline.recover(args.run_id,args.confirm_worker_stopped);result={'status':'lock_released_no_calls_retried'}
        else:
            drafts={}
            for path in args.draft:
                post_id=json.loads(path.read_text(encoding='utf-8-sig'))['id']
                if post_id in drafts:raise ValueError('같은 ID의 초안이 중복됐습니다.')
                drafts[post_id]=path
            result=pipeline.execute(args.run_id,args.ids,resume=args.command=='resume',allow_paid=args.allow_paid,
                max_calls=args.max_calls,drafts=drafts,evidence_checked=args.evidence_checked,
                collect_days=args.collect_days,max_items=args.max_items)
        print(json.dumps(result,ensure_ascii=True,indent=2))
        return 1 if result.get('status')=='failed' else 0
    except (OSError,ValueError,KeyError) as error:
        print(json.dumps({'error':type(error).__name__,'message':str(error)},ensure_ascii=True),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
