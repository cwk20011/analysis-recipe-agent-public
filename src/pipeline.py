"""계획 → 수집/심사 → 검토/등록 → 생성 → 배포 확인을 영구 상태로 연결한다."""
import json
from pathlib import Path
import re
from urllib.parse import urlparse

import judge
from library_audit import read_records
from pipeline_repository import Repository,digest
from pipeline_state import Store,call_states
from recipe_approvals import recipe_sha256


class Pipeline:
    def __init__(self,root,complete=None):
        self.repo=Repository(root,complete)
        self.root=self.repo.root
        self.path=self.root/'data/state/pipeline/state.sqlite3'

    def plan(self,ids):
        posts,configs,catalog,protected,rows,fingerprint=self.repo.context(list(ids))
        journal=call_states(self.path)
        registered={r['id'] for r in catalog['recipes']}
        references={r['id'] for r in catalog['references']}
        jobs={}
        for post_id,post in posts.items():
            votes={name:rows[name].get(post_id) for name in configs}
            keys={name:digest({'post_id':post_id,'judge_config':cfg,'prompt':self.repo.prompt_hash(post)}) for name,cfg in configs.items()}
            states={name:self.repo.vote_state(post,configs[name],votes[name]) for name in configs}
            visual=self.repo.visual_context(post)
            if post_id in registered:status='registered'
            elif post_id in references:status='reference_registered'
            elif post_id in protected:status='awaiting_review'
            elif not post.get('text','').strip() or len(post['text'])>self.repo.input_limit(post):status='awaiting_source_review'
            elif visual['state'] in {'pending','stale'}:status='awaiting_visual_review'
            elif 'review' in states.values():status='awaiting_review'
            elif any(states[n]=='pending' and keys[n] in journal for n in configs):status='awaiting_call_reconciliation'
            elif 'pending' in states.values():status='awaiting_screening'
            elif all(v['screening_status']=='candidate' for v in votes.values()):status='awaiting_recipe'
            elif all(v.get('scope',{}).get('status')=='out_of_scope' and v['screening_status']=='exclude' for v in votes.values()):status='excluded'
            elif all(v.get('scope',{}).get('status')=='in_scope' and
                     v.get('conditions',{}).get('numeric_result',{}).get('status')=='fail' for v in votes.values()):status='awaiting_reference_review'
            else:status='awaiting_review'
            pending=[n for n,s in states.items() if s=='pending'] if status=='awaiting_screening' else []
            jobs[post_id]={'status':status,'screening':states,'pending_judges':pending,'call_keys':keys}
            if visual['state']!='none':
                jobs[post_id]['visual_review']={'state':visual['state'],'sha256':visual['sha256'],
                                               'images':len(visual['images'])}
        return {'input_sha256':fingerprint,'ids':list(ids),'jobs':jobs,
                'paid_calls_needed':sum(len(j['pending_judges']) for j in jobs.values()),
                'notice':'계획은 모델·수록·배포를 실행하지 않습니다. 대기 상태를 완료로 표시하지 않습니다.'}

    def status(self,run_id):
        if not self.path.exists():raise ValueError('실행 기록이 없습니다.')
        store=Store(self.path)
        try:return store.load(run_id)
        finally:store.close()

    def execute(self,run_id,ids=None,*,resume=False,allow_paid=False,max_calls=0,drafts=None,
                evidence_checked=False,collect_days=None,max_items=20,draft_hashes=None):
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}',run_id):raise ValueError('실행 ID 형식이 올바르지 않습니다.')
        if isinstance(max_calls,bool) or not isinstance(max_calls,int) or max_calls<0:raise ValueError('호출 한도는 0 이상의 정수입니다.')
        if allow_paid and max_calls<1:raise ValueError('유료 승인에는 최대 호출 수를 명시하세요.')
        if isinstance(max_items,bool) or not isinstance(max_items,int) or not 1<=max_items<=100:raise ValueError('선택 한도는 1~100편입니다.')
        if resume and not self.path.exists():raise ValueError('재개할 실행이 없습니다.')
        if draft_hashes is not None and (set(draft_hashes)!=set(drafts or {}) or any(
            not isinstance(h,str) or not re.fullmatch(r'[0-9a-f]{64}',h) for h in draft_hashes.values())):
            raise ValueError('모든 초안에 검토한 해시가 필요합니다.')
        store=Store(self.path)
        owner=None;state=None;stage='prepare'
        try:
            if resume:
                owner=store.claim(run_id)
                state=store.load(run_id)
                if ids is not None and list(ids)!=state['request']['ids']:raise ValueError('재개 대상 ID가 다릅니다.')
                if state.get('input_sha256') and self.plan(state['request']['ids'])['input_sha256']!=state['input_sha256']:
                    raise ValueError('원문·기준·모델 설정이 바뀌었습니다. 기존 실행을 재사용하지 않습니다.')
            else:
                if ids is None and collect_days is None:raise ValueError('대상 ID 또는 수집 실행을 지정하세요.')
                initial=self.plan(list(ids or []))
                state={'run_id':run_id,'status':'planned','request':{'ids':list(ids or []),'collect_days':collect_days,
                    'max_items':max_items,'select_new':ids is None},'input_sha256':None if collect_days else initial['input_sha256'],
                    'call_limit':max_calls if allow_paid else None,'jobs':{},'artifact':None,'deployment':None}
                store.create(state)
            if owner is None:owner=store.claim(run_id)
            state.update(status='running',error=None);store.save(state)
            stage='prepare'
            request=state['request']
            if request['collect_days'] and state.get('collection',{}).get('status')!='done':
                stage='collect'
                before=state.get('collection',{}).get('before_ids',list(self.repo.raw()))
                state['collection']={'status':'running','before_ids':before};store.save(state)
                result=self.repo.collect(request['collect_days'])
                state['collection'].update(result)
                if request['select_new']:
                    request['ids']=sorted(set(self.repo.raw())-set(before))[:request['max_items']]
                state['input_sha256']=self.plan(request['ids'])['input_sha256'];store.save(state)
            stage='prepare'
            plan=self.plan(request['ids'])
            if plan['input_sha256']!=state['input_sha256']:raise ValueError('실행 입력이 바뀌었습니다.')
            if allow_paid:
                if state['call_limit'] is None:state['call_limit']=max_calls
                if state['call_limit']!=max_calls:raise ValueError('기존 승인 호출 한도를 변경할 수 없습니다.')
                if plan['paid_calls_needed']>max_calls-store.used(run_id):raise ValueError('예상 호출 수가 남은 승인 한도를 초과합니다.')
                store.save(state)
            stage='screen'
            posts,configs,*_=self.repo.context(request['ids'])
            for post_id,job in plan['jobs'].items():
                if job['status']=='awaiting_screening' and allow_paid:
                    for name in job['pending_judges']:
                        latest=self.plan(request['ids'])
                        if latest['input_sha256']!=state['input_sha256']:
                            raise ValueError('호출 전 실행 입력이 바뀌었습니다.')
                        current=latest['jobs'][post_id]
                        if current['status']!='awaiting_screening' or name not in current['pending_judges']:break
                        if not store.reserve(job['call_keys'][name],run_id,state['call_limit']):
                            break
                        row=self.repo.screen(posts[post_id],configs[name])
                        store.settle(job['call_keys'][name],'recorded_error' if row.get('error') else 'recorded')
                        if row.get('error'):break
                current=self.plan(request['ids'])['jobs'][post_id]
                state['jobs'][post_id]=current;store.save(state)
                if current['status']=='awaiting_recipe' and post_id in (drafts or {}):
                    if not evidence_checked or (self.repo.public_release and draft_hashes is None):
                        current['status']='awaiting_evidence_check'
                    else:
                        stage='register'
                        draft=Path(drafts[post_id])
                        record=json.loads(draft.read_text(encoding='utf-8-sig'))
                        if record.get('id')!=post_id:raise ValueError('초안과 대상 ID가 다릅니다.')
                        expected=(draft_hashes or {}).get(post_id)
                        if expected is not None and recipe_sha256(record)!=expected:
                            raise ValueError('검토 이후 초안이 바뀌었습니다.')
                        state['jobs'][post_id]['draft_sha256']=digest(record);store.save(state)
                        if self.repo.public_release:
                            self.repo.register(draft,expected_sha256=expected,expected_judges=configs)
                        elif expected is None:self.repo.register(draft)
                        else:self.repo.register(draft,expected_sha256=expected)
                        current['status']='registered'
                    state['jobs'][post_id]=current;store.save(state)
                elif current['status']=='registered' and post_id in (drafts or {}):
                    draft=json.loads(Path(drafts[post_id]).read_text(encoding='utf-8-sig'))
                    draft['review_status']='model_consensus'
                    saved=next(r for r in self.repo.catalog()['recipes'] if r['id']==post_id)
                    if recipe_sha256(draft)!=recipe_sha256(saved):raise ValueError('수록된 레시피와 초안이 다릅니다.')
                stage='screen'
            stage='build'
            if self.plan(request['ids'])['input_sha256']!=state['input_sha256']:
                raise ValueError('웹 생성 전에 실행 입력이 바뀌었습니다.')
            state['artifact']=self.repo.build()
            if state.get('deployment',{} ) and state['deployment'].get('artifact_sha256')!=state['artifact']['sha256']:
                state['deployment']=None
            state['status']=self._final_status(state)
            state['paid_calls_reserved']=store.used(run_id)
            store.save(state)
            return state
        except Exception as error:
            if state is None:raise
            if owner is not None and state is not None:
                state['status']='failed';state['error']={'stage':locals().get('stage','prepare'),'kind':type(error).__name__}
                store.save(state)
            if isinstance(error,ValueError) and locals().get('stage') in {'collect','prepare'}:raise
            if isinstance(error,ValueError) and owner is None:raise
            if owner is not None:return state
            raise
        finally:
            if owner is not None:store.release(owner)
            store.close()

    @staticmethod
    def _final_status(state):
        if any(j['status'] not in {'registered','reference_registered','excluded'} for j in state['jobs'].values()):return 'awaiting_review'
        return 'complete' if state.get('deployment') else 'awaiting_deployment'

    def confirm_deployment(self,run_id,artifact_sha256,deployment_id,url):
        if not self.path.exists():raise ValueError('실행 기록이 없습니다.')
        parsed=urlparse(url)
        if (not deployment_id or parsed.scheme!='https' or not parsed.netloc or parsed.username or parsed.password
            or parsed.query or parsed.fragment):raise ValueError('배포 ID와 토큰 없는 HTTPS 주소가 필요합니다.')
        store=Store(self.path);owner=None
        try:
            owner=store.claim(run_id)
            state=store.load(run_id)
            if state['status'] in {'failed','running','planned'}:raise ValueError('현재 실행 상태에서 배포 완료를 기록할 수 없습니다.')
            artifact=state.get('artifact')
            if not artifact or artifact['sha256']!=artifact_sha256:raise ValueError('현재 산출물 해시와 배포 결과가 다릅니다.')
            self.repo.verify_artifact(artifact)
            state['deployment']={'artifact_sha256':artifact_sha256,'deployment_id':deployment_id,'url':url,
                                 'verification':'operator_confirmation'}
            state['status']=self._final_status(state);store.save(state)
            return state
        finally:
            if owner is not None:store.release(owner)
            store.close()

    def recover(self,run_id,worker_stopped=False):
        if not self.path.exists():raise ValueError('실행 기록이 없습니다.')
        store=Store(self.path)
        try:
            store.load(run_id);store.recover(run_id,worker_stopped)
        finally:store.close()
