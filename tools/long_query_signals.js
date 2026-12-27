'use strict';
// Experiment only. Reuse production tokenization, indexing and task predicates read-only.
const fs=require('fs'),path=require('path'),vm=require('vm');
const source=fs.readFileSync(path.join(__dirname,'../web/search_core.js'),'utf8');
const core=vm.runInNewContext(source+'\n({terms,GROUPS,STOP,QUERY_CONTEXT,mainText,checkFields,checkIntent,searchItems,buildIndex,TASKS,NAMED_METHOD})',
  {module:{exports:{}},require},{timeout:10000});
function concepts(text){
  return [...new Set(core.terms(text).filter(t=>!core.STOP.has(t)&&!core.QUERY_CONTEXT.has(t)&&!/^a\d{2}$|^d\d{2}$/.test(t))
    .map(t=>{const group=core.GROUPS.find(g=>g.includes(t));return group?group[0]:t;}))];
}
function signals(job){
  const ids=new Set();for(const r of job.records){
    if(!r.id||ids.has(r.id))throw Error('duplicate/missing record ID');
    if(!['recipes','references'].includes(r.kind))throw Error('unknown record kind');ids.add(r.id);
  }
  const catalog=Object.fromEntries(['recipes','references'].map(k=>[k,job.records.filter(r=>r.kind===k)]));
  const index=core.buildIndex(job.records);
  const primary_concepts={},check_concepts={};
  for(const r of job.records){primary_concepts[r.id]=concepts(core.mainText(r));
    check_concepts[r.id]=concepts(core.checkFields(r).map(x=>x.text).join(' '));}
  const queries=job.queries.map(q=>{
    // Known method identifiers are case-insensitive; capitalization alone is not
    // a safe constraint parser. The generic acronym fallback remains bounded.
    const methods=q.text.match(/\b(?:ANOVA|DBSCAN|CUPAC|CUPED|AIPW|ICC|KAPPA)\b/gi)||[];
    const identifiers=[...new Map([...methods,...(q.text.match(/\b[A-Z][A-Z0-9]{1,9}\b/g)||[]),
      ...(q.text.match(/\b[a-z]{3,}(?:[-–—][a-z]{3,})+\b/gi)||[])]
      .map(t=>[t.toLowerCase(),t])).values()]
      .filter(t=>!/^A\d{2}$|^D\d{2}$/.test(t))
      .filter(t=>!core.terms(t).some(x=>core.GROUPS.some(g=>g.includes(x))));
    const broad_classes=/\bai\b/i.test(q.text)?['AI']:[];
    const hard_terms=identifiers.filter(t=>!/^ai$/i.test(t));
    const codes=q.question_types?.length?q.question_types:(q.text.match(/\b[AD]\d{2}\b/gi)||[]).map(t=>t.toUpperCase());
    const rows=Object.fromEntries(['recipes','references'].map(k=>[k,
      core.searchItems(catalog[k],q.text,codes,job.records.length,index)]));
    const task_matches={},query_tasks=[];
    for(const kind of ['recipes','references'])for(const row of rows[kind]){
      const id=row.search_match?.practical_task?.id;
      if(id){task_matches[row.id]=[id];if(!query_tasks.includes(id))query_tasks.push(id);}
    }
    // Priority comes from the existing task definitions, never catalog row order.
    const order=core.TASKS.map(task=>task.id);
    query_tasks.sort((a,b)=>order.indexOf(a)-order.indexOf(b));
    const bm25=Object.fromEntries(['recipes','references'].map(k=>[k,rows[k].map(r=>({id:r.id,search_match:r.search_match}))]));
    const asks_checks=core.checkIntent(q.text).length>0||/검증|주의|한계|확인|편향|오탐|오경보|미탐|누수|validation|caution|limitation|bias/i.test(q.text);
    const method_concepts=concepts(q.text).filter(t=>core.NAMED_METHOD.test(t)||methods.some(m=>m.toLowerCase()===t));
    return {id:q.id,query_concepts:concepts(q.text),hard_terms,broad_classes,method_concepts,asks_checks,bm25,task_matches,query_tasks};
  });
  return {primary_concepts,check_concepts,queries,lexicon:'read_only_production_core_direct_searchItems_no_suggestions'};
}
if(require.main===module){let input='';process.stdin.setEncoding('utf8');process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{
  try{process.stdout.write(JSON.stringify(signals(JSON.parse(input))));}catch(e){process.stderr.write(String(e));process.exitCode=1;}
});}
module.exports={signals};
