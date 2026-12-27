'use strict';
// 동일한 코드를 브라우저와 Node에서 실행한다. 원문 전체나 비밀값은 검색 입력에 넣지 않는다.
const STOP = new Set(['분석','사례','방법','어떻게','알려줘','찾아줘','하는','위한','관련','실험','평가','개선','측정','추천','사용자','유저','이용자','고객','회원','사람',
  '사람들','어디서','어디','싶다','싶어요','싶습니다','한다','하고','줄이고','줄이려고','줄이는','줄일','줄이기',
  '높이는','높이고','높이려면','높이려고','늘리는','늘리고','시작하기','전에','맞는지','데이터','모델','검증','품질','결과',
  'the','an','and','or','of','for','to','in','is','it','its','on','as','at','by','be','been','are','was','were','this','that',
  'do','does','did','can','could','would','should','how','what','which','who','me','we','our','you','your','if','then','with','from','have','has']);
const PARTICLES = ['으로부터','에게서','에게','에서','으로','까지','부터','처럼','보다','한테','은','는','이','가','을','를','에','로','와','과','도','만','의'];
// 필수 주제 판정에서 제외한 범용 도메인 단어도 순위에는 도움을 준다.
const RANK_STOP = new Set([...STOP].filter(t=>!['실험','평가','개선','측정','추천','데이터','모델','검증','품질','결과','고객','사용자'].includes(t)));
// 작업을 설명하는 일반 표현은 필수 주제에서만 제외한다. 업종·대상은 유지한다.
const QUERY_CONTEXT = new Set(['설계','점검','확인','설정','효과','추정','기능','제품','출시','공개','배포','도입','전후','이전','이후','검토','정책','변경','기준']);
const GROUPING_UNITS = new Set(['지역','시간대','시간','일자','날짜','기간','주차','월','분기','연도',
  '고객군','집단','그룹','세그먼트','유형','항목','채널','기기','상품','제품','국가','도시','점포','매장']);
const GROUPS = [
  ['리텐션','유지율','재방문','retention','잔존율'],
  ['이탈','탈락','중단','포기','이탈률','churn','dropoff'],
  ['가입','등록','signup','sign','onboarding','온보딩'],
  ['구매','결제','주문','전환','구매율','conversion','checkout'],
  ['이상치','극단값','outlier','outliers','winsorization','윈저화'],
  ['실험','테스트','experiment','experiments','testing','abtest'],
  ['검색','순위','랭킹','search','ranking','relevance','관련성'],
  ['광고','마케팅','캠페인','marketing','advertising','ads','advertisement'],
  ['급변','충격','구조변화','shock','shocks'],
  ['데이터품질','정합성','dataquality'],
  ['결측','결측값','누락값','missingvalue','null'],
  ['이상탐지','anomalydetection'],
  ['업리프트','uplift'],
  ['가격','price','prices','pricing'],
  ['탄력성','가격탄력성','elasticity','elasticities'],
  ['수요','demand'],
  ['재고','inventory'],
  ['품절','stockout','stockouts'],
  ['판매','판매량','판매수량','sales'],
  ['예측','forecast','forecasting'],
  ['정밀도','precision'], ['재현율','recall'],
  ['오탐','오경보','falsepositive'], ['미탐','falsenegative'],
  ['임계값','기준값','문턱값','threshold','thresholds'],
  ['변동','변동성','variability'], ['반복','재실행','repeated','replication'],
  ['자기선택','자기선택편향','selfselection'], ['편향','bias'],
  ['행동신호','행동','클릭','implicitfeedback'],
  ['채택','adoption'],
];
// 작업 표현을 연결하는 파생 색인이다. 자료 ID나 회사 질문을 등록하지 않으며,
// 현재 정리된 본문이 작업의 근거 조건을 만족할 때만 검증 후보로 사용한다.
const TASKS = [
  {id:'rating_validation', query:/(?:전문가|교사|사람|평가자|라벨러).*(?:라벨|채점|판정|일치)|(?:라벨|채점|판정).*(?:검증|일치|정확)|분류.*정확도.*검증|평가자\s*일치|inter[ -]?rater\s+(?:agreement|reliability)|(?:human|annotator).*?(?:annotation|rating|agreement|reliability)/i,
    concepts:[/라벨|정답\s*(?:지|집|표본|셋)|골든\s*셋|채점\s*기준|gold(?:en)?[ -]?(?:set|standard)|rubric/i,
      /검증|점검|검수|신뢰(?:도)?|일관(?:성)?|일치(?:도)?|품질|validation|quality|reliability|consistency|agreement/i],
    supports:[/사람|human/i, /채점|판정|심사|judge|rubric/i, /비교|검증|일치|align|calibrat/i],
    terms:'사람 채점 판정 검증 일치', examples:['사람 채점 기준을 어떻게 검증할까', '평가자 간 판단을 비교하는 절차']},
  {id:'pipeline_migration', query:/(?:(?:로그|이벤트|데이터)\s*(?:원천|소스)|파이프라인|원천)\s*(?:전환(?!율)|이관|교체|병행)|(?:로그|이벤트|데이터)\s*(?:이관|이전|교체|병행)|로그\s*전환\s*(?:검증|정합성)|(?:tracking|pipeline|data)\s+migration/i,
    supports:[/이벤트|파이프라인|pipeline/i, /병행|parallel/i, /비교|감사|일치|audit/i],
    terms:'파이프라인 병행 비교 정합성', examples:['기존 로그와 새 로그를 어떻게 대조할까', '원천 전환 전에 누락과 중복을 확인하는 절차']},
  {id:'selection_bias', query:/선택\s*편향|자기\s*선택|selection\s+bias/i,
    supports:[/자기\s*선택|self[ -]?selection|선택\s*편향/i, /보정|비교|인과|실험|가중|propensity/i],
    terms:'자기선택 편향 인과', examples:['스스로 참여한 집단의 선택 편향을 어떻게 점검할까']},
  {id:'ai_output_evaluation', query:/(?:답변|출력|프롬프트).*(?:채점|품질|평가|검증)|(?:answer|output|prompt)\s+(?:quality|evaluation)/i,
    supports:[/생성형|llm|genai|ai\s*(?:출력|답변)/i, /채점|평가|심사|evaluation|judge/i],
    terms:'생성형 평가 채점 오류 검증', examples:['AI 답변의 품질을 어떤 기준으로 채점할까']},
  {id:'evaluation_repeatability', query:/(?:llm|ai|프롬프트|출력|답변).*(?:재현성|재실행|변동|반복|reproducibility|repeatability)/i,
    supports:[/llm|생성형|심사/i, /반복|변동|재실행|재현/i, /평가|검증|채점/i],
    terms:'평가 반복 변동 재실행 검증', examples:['같은 AI 답변을 다시 평가할 때 점수가 얼마나 달라질까']},
];
function taskProfiles(question) {
  return TASKS.flatMap(task=>{
    if(task.query.test(question)) return [task];
    if(!task.concepts?.every(pattern=>pattern.test(question))) return [];
    // Consume only the matched task concepts, not intervening constraints (e.g. ANOVA).
    const residual=task.concepts.reduce((text,pattern)=>text.replace(new RegExp(pattern.source,pattern.flags+'g'),' '),question);
    const short=question.trim().split(/\s+/).length<=4;
    const constraints=terms(residual).filter(t=>!STOP.has(t)&&!QUERY_CONTEXT.has(t)&&(short||/^[a-z]/.test(t)));
    return [{...task,query_constraints:constraints}];
  });
}
function supportsTask(task,item) {
  const text=[mainText(item),...checkFields(item).map(row=>row.text)].join(' ');
  return task.supports.every(pattern=>pattern.test(text));
}
function productDemand(question) { return /기능.*수요|수요.*기능|feature.*demand|demand.*feature/i.test(question); }
const NAMED_METHOD=/^(?:cupac|cuped|aipw|이중차분|회귀불연속|업리프트|탄력성|cohenkappa|fleisskappa|kappa|카파|icc|krippendorff)$/i;
const RANDOM_TRIAL=/무작위\s*(?:(?:배정|대조|비교)\s*){0,2}실험|randomi[sz]ed[ -]+(?:controlled[ -]+)?(?:experiment|trial)/i;
const AB_TRIAL=/a\s*\/\s*b|\babtest\b/i;
function tokens(text) {
  // 정해진 전문 용어만 정규화한다. 모든 공백을 없애면 다른 주제가 합쳐진다.
  const normalized = String(text || '').toLowerCase()
    .replace(/\bcontrol[ -]+groups?\b|\bhold[ -]?(?:out|back)\b|홀드\s*(?:아웃|백)|미노출\s*군/g,'대조군')
    .replace(/신기능/g,'기능')
    .replace(/\bt[ -]tests?\b/g,'ttest')
    .replace(/a\s*\/\s*b/g,' abtest ').replace(/구조\s+변화/g,'구조변화')
    .replace(/데이터\s*(?:품질|정합성)/g,'데이터품질')
    .replace(/\bdata\s+quality\b/g,'dataquality')
    .replace(/\bdifferences?[ -]+in[ -]+differences\b/g,'이중차분')
    .replace(/\bcausal[ -]+inference\b/g,'인과추론')
    .replace(/\bcohen(?:'s)?\s+kappa\b|코헨\s*(?:의\s*)?카파/g,'cohenkappa')
    .replace(/\bfleiss(?:'s)?\s+kappa\b/g,'fleisskappa')
    .replace(/차분의?\s*차분|차이의\s*차이/g,'이중차분')
    .replace(/이상\s+탐지/g,'이상탐지')
    .replace(/\banomaly\s+detection\b/g,'anomalydetection')
    .replace(/이탈예측/g,'이탈 예측')
    .replace(/품질평가/g,'품질 평가')
    .replace(/\bmissing\s+values?\b/g,'missingvalue');
  const phrases = normalized.replace(/\bimplicit[ -]+feedback\b/g,'implicitfeedback')
    .replace(/\bfalse[ -]+positives?\b/g,'falsepositive').replace(/\bfalse[ -]+negatives?\b/g,'falsenegative')
    .replace(/\bself[ -]+selection\b/g,'selfselection').replace(/자기\s+선택/g,'자기선택');
  const raw = phrases.match(/[a-z0-9]+|[가-힣]+/g) || [];
  return raw.map(t => { if (/[가-힣]/.test(t) && !STOP.has(t)) {
    t=t.replace(/(?:했을|했는지|했다|하는|하려고|하려면|하고)$/,'');
    for (const p of PARTICLES) { if (t.endsWith(p) && t.length-p.length>=2) { t=t.slice(0,-p.length); break; } }
    // 지역별·시간대별로 같은 집계 표현도 주제어를 보존해 비교한다.
    if (t.endsWith('별') && GROUPING_UNITS.has(t.slice(0,-1))) t=t.slice(0,-1);
  } return t; }).filter(t => t.length>=2);
}
function terms(text) { return [...new Set(tokens(text))]; }
function expanded(text) {
  const found = new Set(terms(text));
  for (const group of GROUPS) if (group.some(t => found.has(t))) for (const t of group) found.add(t);
  return found;
}
function mainText(item) {
  // 정리된 핵심 결과도 주제를 나타낸다. 비교 맥락·주의사항의 우연한 언급은 포함하지 않는다.
  return [item.title, item.case_summary || item.summary, ...(item.approach || []),
    ...(item.evidence || []).map(e=>e.claim), item.recipe?.when_to_use, ...(item.keywords || [])].filter(Boolean).join(' ');
}
function checkFields(item) {
  const rows=[];
  for(const [field,values] of [['validation',item.recipe?.validation],['cautions',item.recipe?.outputs_and_cautions?.cautions]])
    for(const text of Array.isArray(values)?values:[]) if(typeof text==='string' && text.trim()) rows.push({field,text});
  if(typeof item.limitations==='string' && item.limitations.trim()) rows.push({field:'limitations',text:item.limitations});
  return rows;
}
function topicFields(item) {
  return [{field:'title',text:item.title},{field:item.case_summary?'case_summary':'summary',text:item.case_summary||item.summary},
    ...(item.approach||[]).map(text=>({field:'approach',text})),
    ...(item.evidence||[]).map(e=>({field:'evidence',text:e.claim})),
    {field:'when_to_use',text:item.recipe?.when_to_use},...(item.keywords||[]).map(text=>({field:'keywords',text}))]
    .filter(x=>typeof x.text==='string' && x.text.trim());
}
function conceptHits(words,hay) {
  const concepts=new Map();
  for(const t of words) {
    const group=GROUPS.findIndex(g=>g.includes(t)), key=group>=0?'group:'+group:t;
    const hit=hay.has(t) || (group>=0 && GROUPS[group].some(s=>hay.has(s)));
    concepts.set(key,(concepts.get(key)||false)||hit);
  }
  return {size:concepts.size,hits:[...concepts.values()].filter(Boolean).length};
}
function checkIntent(question) {
  // 원래 업종과 동일한 사례라는 뜻이 아니라 오류/판정 기준의 검증 관점을 찾는다.
  return /차단|이용\s*제한|과다\s*사용|레이트\s*리밋|어뷰저|어뷰징|사기|오분류|(?:^|[^가-힣a-z])봇(?:$|[^가-힣a-z]|탐지|차단|판별|을|의|이)|경보|오탐|오경보|미탐|문턱값|임계값|기준값|false[ -]?(?:positive|negative)|\b(?:fraud|abuse|bot|alert|threshold)\b/i.test(question)
    ? ['임계값','오탐','미탐','정밀도','재현율'] : [];
}
function scopeExclusion(text) {
  return /제시하지\s*않|다루지\s*않|(?:예측|분석|사례|방법|모형)(?:이|가|은|는)?\s*아니/i.test(text);
}
// 필드별 BM25: 양수 IDF, k1=1.2, b=.75. 제목은 2배, 동의어는 .35배.
// 중복 동의어는 최대 점수 하나만 사용해 확장 단어 수가 순위를 부풀리지 않는다.
function buildIndex(items) {
  const fields=['title','body','checks'], docs=new Map(), df=new Map(), checkDf=new Map(), totals={title:0,body:0,checks:0};
  for(const item of items) {
    const doc={}, present=new Set(), checkPresent=new Set();
    for(const field of fields) {
      // 질문 예문도 원래 본문이 해당 검증 작업의 근거 조건을 충족할 때만 색인한다.
      const taskText=TASKS.filter(task=>supportsTask(task,item)).flatMap(task=>task.examples).join(' ');
      const text=field==='title'?item.title:field==='checks'?[...checkFields(item).map(x=>x.text),taskText].join(' '):mainText({...item,title:''});
      const list=tokens(text).filter(t=>!RANK_STOP.has(t));
      const tf=new Map(); for(const t of list) {tf.set(t,(tf.get(t)||0)+1);(field==='checks'?checkPresent:present).add(t);}
      doc[field]={tf,length:list.length}; totals[field]+=list.length;
    }
    docs.set(item,doc); for(const t of present) df.set(t,(df.get(t)||0)+1);
    for(const t of checkPresent) checkDf.set(t,(checkDf.get(t)||0)+1);
  }
  return {docs,df,checkDf,count:items.length,avg:Object.fromEntries(fields.map(f=>[f,totals[f]/(items.length||1)]))};
}
function bm25(index,item,query,fields=['title','body']) {
  const groups=new Map();
  for(const t of query.filter(t=>!RANK_STOP.has(t)&&!/^[ad]\d{2}$/.test(t))) {
    const g=GROUPS.findIndex(xs=>xs.includes(t)), key=g<0?t:'group:'+g;
    if(!groups.has(key)) groups.set(key,{exact:new Set(),variants:g<0?[t]:GROUPS[g]});
    groups.get(key).exact.add(t);
  }
  let total=0;
  for(const group of groups.values()) {
    let best=0;
    for(const t of group.variants) {
      const df=(fields[0]==='checks'?index.checkDf:index.df).get(t)||0;
      if(!df) continue;
      const idf=Math.log(1+(index.count-df+.5)/(df+.5));
      let score=0;
      for(const field of fields) {
        const f=index.docs.get(item)[field], tf=f.tf.get(t)||0;
        if(tf) score+=(field==='title'?2:1)*idf*tf*2.2/(tf+1.2*(.25+.75*f.length/(index.avg[field]||1)));
      }
      best=Math.max(best,score*(group.exact.has(t)?1:.35));
    }
    total+=best;
  }
  return total;
}
function isQuasi(text) {
  return /준\s*실험|quasi[ -]?experiment|자연\s*실험|natural experiment|이중차분|차분의 차분|difference[ -]in[ -]differences|회귀불연속|regression discontinuity/i.test(text)
    || (/\bAIPW\b|augmented inverse propensity/i.test(text) && /관측\s*(자료|데이터)|관찰\s*(자료|데이터)|observational/i.test(text));
}
function searchItems(items, question, questionTypes, limit=5, index=buildIndex(items)) {
  const raw=terms(question);
  const tasks=taskProfiles(question);
  const queryTopics=expanded(question);
  const namedCausal=raw.some(t=>['이중차분','회귀불연속','aipw'].includes(t));
  const specific=raw.filter(t => !STOP.has(t) && !QUERY_CONTEXT.has(t) && !/^[ad]\d{2}$/.test(t) && !GROUPS[5].includes(t)
    && !(namedCausal && t==='인과추론'));
  const requested=(Array.isArray(questionTypes)?questionTypes:(questionTypes?[questionTypes]:[])).map(x=>x.toUpperCase());
  const quasi=/준\s*실험|quasi[ -]?experiment/i.test(question);
  const decisionDomain=/(?:(?:^|[^가-힣a-z])봇(?:$|[^가-힣a-z]|탐지|차단|판별|을|의|이)|어뷰징|사기|\b(?:fraud|abuse|bots?)\b|(?:계정|사용자|이용자|이용).*?(?:제한|차단))/i;
  const trialQuery=AB_TRIAL.test(question) || /비교\s*실험|통제\s*실험|controlled[ -]+(?:experiment|trial)/i.test(question);
  return items.map(item=>{
    if(requested.length && !(item.question_types || []).some(t=>requested.includes(t))) return null;
    const primary=mainText(item), hay=expanded(primary);
    const focus=[item.title,item.case_summary||item.summary,item.recipe?.when_to_use].filter(Boolean).join(' ');
    const task=tasks.find(t=>supportsTask(t,item) && (t.query_constraints||[]).every(word=>hay.has(word)));
    // 데이터 전환을 구매 전환으로, 기능 수요를 상품 재고 수요로 바꾸지 않는다.
    if(tasks.some(t=>t.id==='pipeline_migration' && !supportsTask(t,item))) return null;
    if(productDemand(question) && !/기능|feature/i.test(focus)) return null;
    if(!task && /구매|결제|주문|checkout/i.test(question) && !/구매|결제|주문|checkout/i.test(focus)) return null;
    if(RANDOM_TRIAL.test(question) && !/무작위|randomi[sz]/i.test(primary)) return null;
    if(trialQuery && !(item.question_types||[]).some(t=>['A02','A11','D01'].includes(t))
        && !/실험|무작위|벤치마크|benchmark|experiment/i.test([item.title,item.case_summary||item.summary].join(' '))) return null;
    // 검색 관련성의 '순위'와 업리프트 대상 선정의 '순위'는 같은 주제가 아니다.
    const searchAnchors=['검색','search','relevance','관련성','retrieval'];
    const topic=terms([item.title,item.case_summary||item.summary,item.recipe?.when_to_use].filter(Boolean).join(' '));
    if(raw.some(t=>searchAnchors.includes(t)) && !topic.some(t=>searchAnchors.includes(t))) return null;
    // 광고를 명시한 질문은 일반 검색 관련성·구매 예측만으로 통과시키지 않는다.
    if(['광고','ads','advertising','advertisement'].some(t=>raw.includes(t)) && !GROUPS[7].some(t=>hay.has(t))) return null;
    if(quasi && !isQuasi(primary)) return null;
    if(quasi && isQuasi(primary)) { hay.add('준실험'); hay.add('인과추론'); hay.add('quasi'); hay.add('experiment'); }
    if(raw.includes('이탈') && !hay.has('이탈')) return null;
    const concepts=conceptHits(specific,hay), hits=concepts.hits;
    // 짧은 주제어는 세 개까지 모두 맞춘다. 긴 문장에는 기존 부분 일치를 유지한다.
    const shortQuery=String(question).trim().split(/\s+/).length<=3;
    // 명시한 분석 주제의 두 개념이 핵심 본문에도 함께 있을 때만 업종·자료 제약을 보조 맥락으로 둔다.
    // 한 단어의 우연한 일치나 주의사항의 언급만으로 이 예외를 적용하지 않는다.
    const anchoredTopic=[['가격','탄력성'],['수요','예측']].some(pair=>pair.every(t=>queryTopics.has(t)&&hay.has(t)));
    const requiredHits=Math.min(anchoredTopic?2:3,shortQuery?concepts.size:Math.ceil(concepts.size*0.6));
    const namedMethods=specific.filter(t=>NAMED_METHOD.test(t));
    const methodsMatch=namedMethods.every(t=>hay.has(t));
    if(!methodsMatch) return null;
    const topicMatch=methodsMatch && (!concepts.size || hits>=requiredHits) && (!decisionDomain.test(question) || decisionDomain.test(focus))
      && (!raw.includes('llm') || /\bllm\b|언어\s*모델|생성형/i.test(focus));
    const asksChecks=/검증|주의|한계|확인|편향|오탐|오경보|미탐|누수|validation|caution|limitation|bias/i.test(question);
    const checks=checkFields(item).filter(row=>asksChecks || !scopeExclusion(row.text));
    const checkHay=expanded(checks.map(x=>x.text).join(' ')), intent=checkIntent(question);
    const intentHits=conceptHits(intent,checkHay);
    const exactChecks=checks.filter(row=>{const h=conceptHits(specific,expanded(row.text));return h.size>0 && h.hits===h.size;});
    const checkMatch=methodsMatch && (exactChecks.length>0 || (intent.length>0 && intentHits.hits>=2));
    if(!topicMatch && !checkMatch && !task) return null;
    const kind=task?'validation':topicMatch?'topic':'validation';
    let score=task ? .45*bm25(index,item,terms(task.terms)) : topicMatch?bm25(index,item,raw):.45*bm25(index,item,intent.length?intent:raw,['checks']);
    if(task && !score) score=.1;
    // 준실험 정규식의 띄어쓰기 매칭은 BM25의 단어 분리와 별도로 유지한다.
    if(!score && quasi && isQuasi(primary)) score=.1;
    if(!score && requested.length) score=1;
    if(!score) return null;
    const result={...item}; delete result.keywords;
    const matched=task?[...topicFields(item),...checkFields(item)].filter(row=>task.supports.some(pattern=>pattern.test(row.text))):
      (topicMatch?topicFields(item):intent.length?checks:exactChecks).filter(row=>conceptHits(
        intent.length && !topicMatch?intent:specific.length?specific:raw,expanded(row.text)).hits>0);
    result.search_match={kind,label:kind==='topic'?'주제 일치':'검증 관점',
      fields:[...new Set(matched.map(x=>x.field))],
      evidence_scope:kind==='topic'?'curated_topic':'curated_reuse_guidance',
      excerpts:matched.slice(0,2).map(x=>({field:x.field,text:x.text.slice(0,240)}))};
    if(task) result.search_match.practical_task={id:task.id,questions:task.examples};
    result.match_reasons=[kind==='topic'?'제목·핵심 내용의 주제 일치를 확인하고 BM25로 정렬했습니다. 관련성을 확인하세요.':
      '다른 분야에서 가져올 수 있는 검증·주의 후보입니다. 현재 문제의 적용 조건을 확인하세요. 원문에서 이번 문제의 효과를 검증한 것은 아닙니다.'];
    return {score,kind,result};
  }).filter(Boolean).sort((a,b)=>(a.kind==='topic'?0:1)-(b.kind==='topic'?0:1) || b.score-a.score || a.result.id.localeCompare(b.result.id)).slice(0,limit).map(x=>x.result);
}
function partialQuerySuggestions(catalog, question, codes, index) {
  // 전체 단어의 앞쪽 쌍만 고르지 않고, 희소한 핵심 개념을 보존한다.
  const words=terms(question).filter(t=>!RANK_STOP.has(t) && !QUERY_CONTEXT.has(t) && !/^[ad]\d{2}$/.test(t)).slice(0,12);
  // Preserve unmatched explicit identifiers too, rather than silently dropping a new named method.
  const methods=[...new Set([...terms(question).filter(t=>NAMED_METHOD.test(t)),
    ...taskProfiles(question).flatMap(t=>t.query_constraints||[]).filter(t=>/^[a-z]/.test(t))])];
  const suggestions=[], candidates=[], seen=new Set();
  const critical=words.filter(t=>['결측','결측값','누락값','오탐','미탐','편향','누수','정합성','임계값'].includes(t));
  const quasiScope=/준\s*실험|quasi[ -]?experiment|자연\s*실험|natural experiment/i.test(question);
  const trialScope=/비교\s*실험|통제\s*실험|controlled[ -]+(?:experiment|trial)/i.test(question);
  const add=(parts)=>{
    if(!methods.every(t=>parts.includes(t)) || (critical.length && !critical.some(t=>parts.includes(t)))) return;
    const trialPrefix=RANDOM_TRIAL.test(question)?['무작위','실험']:AB_TRIAL.test(question)?['A/B','실험']:trialScope?['비교','실험']:[];
    const prefix=[...(quasiScope?['준실험']:[]),...trialPrefix,...(productDemand(question)?['기능']:[])];
    const query=[...new Set([...prefix,...parts])].join(' ');
    if(seen.has(query) || query===question.trim()) return;
    seen.add(query);
    const score=parts.reduce((sum,t)=>sum+(critical.includes(t)?10:0)+Math.log(1+index.count/(1+(index.df.get(t)||index.checkDf.get(t)||0))),0);
    candidates.push({query,score});
  };
  for(let i=0;i<words.length;i++) {
    for(let j=i+1;j<words.length;j++) add([words[i],words[j]]);
    if(critical.includes(words[i]) || methods.includes(words[i])) add([words[i]]);
  }
  for(const {query} of candidates.sort((a,b)=>b.score-a.score)) {
    if(['recipes','references'].some(kind=>searchItems(catalog[kind]||[],query,codes,1,index).length)) {
      suggestions.push({query,scope:'partial_question',notice:'질문의 일부 관점만 다룰 수 있는 재검색 후보입니다. 원래 조건과 미해결 범위를 따로 확인하세요.'});
      if(suggestions.length>=3) break;
    }
  }
  return suggestions;
}
function searchLibrary(catalog, question, questionTypes=[], limit=5) {
  const codes=questionTypes.length?questionTypes:((question.match(/\b[AD]\d{2}\b/gi)||[]).map(x=>x.toUpperCase()));
  const sources={}, index=buildIndex([...(catalog.recipes||[]),...(catalog.references||[])]);
  for(const kind of ['recipes','references']) sources[kind]=catalog._errors?.[kind] ? {status:'error',message:'자료를 불러오지 못했습니다. 자료 부재를 뜻하지 않습니다.'} : {status:'ok',data:{results:searchItems(catalog[kind],question,codes,limit,index)}};
  const error=Object.values(sources).some(s=>s.status==='error');
  const found=Object.values(sources).some(s=>s.data?.results.length);
  const complex=terms(question).filter(t=>!STOP.has(t) && !QUERY_CONTEXT.has(t)).length>=3;
  const query_suggestions=!error && (!found || complex)?partialQuerySuggestions(catalog,question,codes,index):[];
  return {question,sources,query_suggestions,search_mode:'shared_bm25',next_step:error?'resolve_search_error':found?'review_relevance':'consider_web_search',notice:'BM25 주제·검증 검색 후보입니다. 주제 일치와 검증 관점을 구분하고 적용 조건을 확인하세요. 웹 검색은 실행하지 않았습니다.'};
}
if(typeof module !== 'undefined') {
  module.exports={searchItems,searchLibrary};
  if(require.main===module){let input='';process.stdin.setEncoding('utf8');process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{try {const x=JSON.parse(input);process.stdout.write(JSON.stringify(searchLibrary(x.catalog,x.question,x.question_types,x.limit)));}catch(e){process.stderr.write(String(e));process.exitCode=1;}});}
}
