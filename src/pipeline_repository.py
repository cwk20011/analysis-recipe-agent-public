"""기존 수집·심사·등록·문서·웹 생성 코드의 파이프라인 어댑터."""
import contextlib
import csv
import hashlib
import io
import json
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml
import judge
import llm
from judge_input_policy import input_limit
from library_audit import read_records
from recipe_approvals import ensure_approved, recipe_sha256
from settings import is_public_release, load_public_consensus_judges
from visual_evidence import load_context, evidence_transcripts

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
import export_site
import register_consensus_recipe
import render_recipes


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


class Repository:
    def __init__(self,root,complete=None):
        self.root=Path(root).resolve()
        self.complete=complete or llm.complete
        self.public_release=is_public_release(self.root)

    def raw(self):
        from source_revisions import load_posts
        return load_posts(self.root)

    def config(self):
        if self.public_release:
            return load_public_consensus_judges(self.root, set(llm.PROVIDERS))
        from operations_policy import OPERATIONS_JUDGES

        cfg=yaml.safe_load((self.root/'config/judges.yaml').read_text(encoding='utf-8'))
        names=cfg['active']
        if names!=list(OPERATIONS_JUDGES):
            raise ValueError('현재 합의 등록 정책의 두 운영 모델 설정이 필요합니다.')
        configs={r['name']:dict(r,max_attempts=1) for r in cfg['judges'] if r['name'] in names}
        if set(configs)!=set(names):raise ValueError('운영 모델 설정이 누락됐습니다.')
        for value in configs.values():
            if value['provider']!='openai_compat':raise ValueError('현재 운영 실행부는 선택한 API 경로만 지원합니다.')
            if not isinstance(value.get('max_tokens'),int) or isinstance(value['max_tokens'],bool) or not 1<=value['max_tokens']<=4096:
                raise ValueError('파이프라인 출력 한도는 1~4096토큰이어야 합니다.')
        return configs

    def prompt_hash(self,post):
        prompt=self.judge_prompt(post)
        return digest({'system':llm.JUDGE_SYSTEM,'user':prompt})

    def visual_context(self,post):
        return load_context(self.root,post)

    def judge_prompt(self,post):
        types,_=judge.load_types(self.root)
        context=self.visual_context(post)
        return judge.build_prompt(post,types,self.root / judge.PROMPT_FILE,
            max_chars=self.input_limit(post),visual_context=context if context['state']=='reviewed' else None)

    def input_limit(self,post):
        return input_limit(self.root,post)

    def approval_check(self,records):
        review=self.root/'data/review'
        ensure_approved(records,legacy=review/'manual_scoring.csv',v4=review/'manual_scoring_v4.csv',
            approvals=review/'recipe_approvals.csv',v5=review/'manual_scoring_v5_draft.csv',
            consensus=review/'consensus_approvals.jsonl',public_release=self.public_release)

    def catalog(self):
        if not self.public_release and not all(
            (self.root/f'data/{kind}/{kind}.jsonl').is_file() for kind in ('recipes','references')
        ):
            raise FileNotFoundError('정본 자료 파일이 없습니다.')
        recipes=read_records(self.root/'data/recipes/recipes.jsonl')
        self.approval_check(recipes)
        if len({r['id'] for r in recipes})!=len(recipes):raise ValueError('레시피 ID 중복')
        for record in recipes:
            if not re.fullmatch(r'[0-9a-f]{12}',record['id']):raise ValueError('레시피 ID 형식 오류')
            render_recipes.validate_recipe_record(record)
        refs=read_records(self.root/'data/references/references.jsonl')
        refs=[r for r in refs if r.get('review_status')=='사용자 승인' and r.get('category')=='방법론 참고자료']
        return {'recipes':recipes,'references':refs,'_errors':{}}

    def context(self,ids):
        posts=self.raw();configs=self.config();catalog=self.catalog()
        if len(set(ids))!=len(ids) or set(ids)-posts.keys():raise ValueError('대상 ID 중복 또는 원문 누락')
        if any(not re.fullmatch(r'[0-9a-f]{12}',i) for i in ids):raise ValueError('대상 ID 형식 오류')
        protected=set()
        for filename in ('manual_scoring.csv','manual_scoring_v4.csv','manual_scoring_v5_draft.csv'):
            review=self.root/'data/review'/filename
            if review.exists():
                with review.open(encoding='utf-8-sig',newline='') as stream:
                    protected.update(r['id'] for r in csv.DictReader(stream) if r.get('id'))
        protected.update(r['id'] for r in read_records(self.root/'data/state/screening_review_decisions.jsonl'))
        judgments=self.root/'data/judgments'
        history=judgments.rglob('*.jsonl') if self.public_release else (
            path for name in configs for path in judgments.rglob(f'{name}.jsonl'))
        for path in history:
            protected.update(r['id'] for r in read_records(path) if r.get('run_mode')=='evaluation')
        rows={name:{r['id']:r for r in read_records(self.root/f'data/judgments/{name}.jsonl')} for name in configs}
        selected={i:posts[i] for i in ids}
        identity={'posts':selected,'configs':configs,'prompt_hashes':{i:self.prompt_hash(p) for i,p in selected.items()}}
        visuals={i:{'state':c['state'],'sha256':c['sha256']} for i,p in selected.items()
                 if (c:=self.visual_context(p))['state']!='none'}
        if visuals:identity['visual_contexts']=visuals
        fingerprint=digest(identity)
        return selected,configs,catalog,protected,rows,fingerprint

    def vote_state(self,post,cfg,row):
        if row is None:return 'pending'
        if self.public_release and row.get('judge_config_sha256')!=digest(cfg):return 'review'
        if (row.get('judge')!=cfg['name'] or row.get('provider')!=cfg['provider'] or row.get('model')!=cfg['model']
            or row.get('prompt_version')!=judge.PROMPT_VERSION or row.get('run_mode')!='screen'
            or row.get('prompt_sha256')!=self.prompt_hash(post) or row.get('url')!=post.get('url')
            or row.get('error') or row.get('text_truncated') or row.get('screening_status') not in {'candidate','exclude','needs_review'}):
            return 'review'
        if row['screening_status']=='candidate':
            context=self.visual_context(post)
            transcripts=evidence_transcripts(context)
            results=evidence_transcripts(context,results_only=True)
            valid=judge.load_types(self.root)[1]
            prompt_text=post['text'][:self.input_limit(post)]
            if row.get('scope',{}).get('status')!='in_scope' or not row.get('question_types') or not set(row['question_types'])<=valid:return 'review'
            for c in judge.CONDITIONS:
                item=row.get('conditions',{}).get(c,{})
                evidence=item.get('evidence','')
                if not isinstance(evidence,str):return 'review'
                if c=='numeric_result' and not judge.contains_numeric_literal(evidence):return 'review'
                in_body=judge.evidence_in_text(evidence,prompt_text)
                in_visual=judge.evidence_in_text(evidence,results if c=='numeric_result' else transcripts)
                if item.get('status')!='pass' or not item.get('counted') or not (in_body or in_visual):return 'review'
        return 'cached'

    def screen(self,post,cfg):
        types,valid=judge.load_types(self.root)
        context=self.visual_context(post)
        if context['state'] not in {'none','reviewed'}:raise ValueError('이미지 근거를 먼저 확인하세요.')
        row=judge.judge_one(cfg,post,types,valid,call=self.complete,
            prompt_path=self.root / judge.PROMPT_FILE,max_chars=self.input_limit(post),
            visual_context=context if context['state']=='reviewed' else None)
        row['run_mode']='screen'
        if self.public_release:
            row['judge_config_sha256']=digest(cfg)
        folder=self.root/'data/judgments';folder.mkdir(parents=True,exist_ok=True)
        with (folder/f'{cfg["name"]}.jsonl').open('a',encoding='utf-8',newline='\n') as stream:
            stream.write(json.dumps(row,ensure_ascii=False)+'\n')
        return row

    def register(self,draft,expected_sha256=None,*,expected_judges=None):
        with contextlib.redirect_stdout(io.StringIO()):
            register_consensus_recipe.register(Path(draft),self.root,expected_sha256=expected_sha256,
                expected_judges=expected_judges)

    def collect(self,days):
        if isinstance(days,bool) or not isinstance(days,int) or not 1<=days<=3650:raise ValueError('수집 기간은 1~3650일입니다.')
        result=subprocess.run([sys.executable,str(self.root/'src/collect.py'),'--days',str(days)],cwd=self.root,
                              capture_output=True,timeout=1800)
        if result.returncode:raise RuntimeError('수집 명령을 완료하지 못했습니다.')
        return {'status':'done','latest_run':read_records(self.root/'data/state/collect_runs.jsonl')[-1]}

    def build(self):
        catalog=self.catalog()
        sources_sha256=self.source_hash()
        parent=self.root/'data/state/pipeline/artifacts'
        if not parent.resolve().is_relative_to(self.root):raise ValueError('산출물 경로 이탈')
        parent.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(prefix='building-',dir=parent) as directory:
            staging=Path(directory)
            manifest=self._populate(staging,catalog)
            if sources_sha256!=self.source_hash() or digest(catalog)!=digest(self.catalog()):
                raise ValueError('웹 생성 중 입력이 변경됐습니다.')
            manifest['sources_sha256']=sources_sha256
            sha=digest(manifest);final=parent/sha
            if final.exists():self.verify_artifact({'path':str(final.relative_to(self.root)),'sha256':sha})
            else:
                (staging/'snapshot.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
                staging.rename(final)
            return {'path':str(final.relative_to(self.root)),'sha256':sha,**{k:manifest[k] for k in ('library_sha256','counts')}}

    def _populate(self,staging,catalog):
        docs=staging/'recipes';docs.mkdir()
        for record in catalog['recipes']:
            (docs/f'{record["id"]}.md').write_text(render_recipes.render_case(record),encoding='utf-8')
        (docs/'index.md').write_text(render_recipes.render_index(catalog['recipes']),encoding='utf-8')
        cfg=yaml.safe_load((self.root/'config/question_types.yaml').read_text(encoding='utf-8'))
        types={item['id']:{'name':item['name'],'description':item['desc']}
               for group in ('analyst','data_scientist') for item in cfg[group]}
        with contextlib.redirect_stdout(io.StringIO()):
            export_site.export(staging/'web',source=catalog,question_types=types,web_dir=self.root/'web')
        exported=json.loads((staging/'web/catalog.json').read_text(encoding='utf-8'))
        if any(exported[k]!=catalog[k] for k in ('recipes','references')):raise ValueError('생성한 웹과 정본이 다릅니다.')
        probe=subprocess.run(['node',str(self.root/'web/search_core.js')],
            input=json.dumps({'catalog':exported,'question':'설치 점검','limit':5}),capture_output=True,text=True,encoding='utf-8',timeout=20,check=True)
        if any(v['status']!='ok' for v in json.loads(probe.stdout)['sources'].values()):raise ValueError('검색 자료 생성 검사 실패')
        files={p.relative_to(staging).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted(staging.rglob('*')) if p.is_file()}
        manifest={'files':files,'library_sha256':digest(catalog),
                  'counts':{k:len(catalog[k]) for k in ('recipes','references')}}
        return manifest

    def verify_artifact(self,artifact):
        folder=(self.root/artifact['path']).resolve()
        if not folder.is_relative_to((self.root/'data/state/pipeline/artifacts').resolve()):raise ValueError('산출물 경로 이탈')
        manifest=json.loads((folder/'snapshot.json').read_text(encoding='utf-8'))
        if digest(manifest)!=artifact['sha256']:raise ValueError('산출물 목록 변경')
        actual={p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}
        if actual!=set(manifest['files'])|{'snapshot.json'}:raise ValueError('산출물 파일 목록 변경')
        if any(p.is_symlink() or not p.resolve().is_relative_to(folder) for p in folder.rglob('*')):
            raise ValueError('산출물 경로 이탈')
        for name,sha in manifest['files'].items():
            path=(folder/name).resolve()
            if not path.is_relative_to(folder) or hashlib.sha256(path.read_bytes()).hexdigest()!=sha:raise ValueError('산출물 내용 변경')
        if manifest['library_sha256']!=digest(self.catalog()):raise ValueError('정본이 바뀌어 웹을 다시 생성해야 합니다.')
        if manifest['sources_sha256']!=self.source_hash():raise ValueError('검색·웹 입력이 바뀌어 다시 생성해야 합니다.')

    def source_hash(self):
        inputs={name:hashlib.sha256((self.root/name).read_bytes()).hexdigest() for name in
                ('web/app.js','web/index.html','web/style.css','web/search_core.js','config/question_types.yaml')}
        inputs['renderer']=hashlib.sha256(Path(render_recipes.__file__).read_bytes()).hexdigest()
        return digest(inputs)
