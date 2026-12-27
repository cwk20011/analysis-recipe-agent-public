'use strict';
const $ = (selector) => document.querySelector(selector);
const state = {catalog: null, recipes: [], references: [], tab: 'all', query: '', type: '', serial: 0, failures: []};
const el = (tag, text, className) => { const node = document.createElement(tag); if (text != null) node.textContent = text; if (className) node.className = className; return node; };
function renderCriteriaTypes() {
  const types = state.catalog?.question_types;
  if (!types) return;
  for (const prefix of ['A', 'D']) {
    const list = $('#criteria-types-' + prefix);
    list.replaceChildren();
    Object.entries(types).filter(([code]) => code.startsWith(prefix)).sort(([a], [b]) => a.localeCompare(b)).forEach(([code, item]) => {
      const term = el('dt');
      term.append(el('span', code, 'criteria-code'), el('span', item.name));
      list.append(term, el('dd', item.description || ''));
    });
  }
}
function listSection(parent, title, items, ordered = false) {
  if (!items || !items.length) return;
  parent.append(el('h3', title)); const list = el(ordered ? 'ol' : 'ul');
  items.forEach(item => list.append(el('li', typeof item === 'string' ? item : [item.claim, item.context].filter(Boolean).join(' — ')))); parent.append(list);
}
function matchSummary(parent, item, detailed = false) {
  const match = item.search_match;
  if (!match) return;
  parent.append(el('p', match.label || '검색 후보', 'search-match'));
  if (match.kind === 'validation') parent.append(el('p', '다른 분야에서 참고할 검증·주의 후보입니다. 현재 문제의 적용 조건을 확인하세요.', 'search-match'));
  for (const row of (match.excerpts || []).slice(0, detailed ? 2 : 1)) {
    const label = ({validation: '검증 절차', cautions: '주의사항', limitations: '자료의 한계',
      title: '제목', case_summary: '사례 요약', summary: '요약', approach: '분석 방법',
      evidence: '근거', when_to_use: '활용 조건', keywords: '주제어'})[row.field];
    if (label) parent.append(el('p', label + ': ' + row.text, 'search-match'));
  }
}
function detail(item, kind) {
  const dialog = $('#detail'), body = $('#detail-body'), badge = $('#detail-kind');
  badge.className = 'pill' + (kind === 'references' ? ' ref' : ''); badge.textContent = kind === 'recipes' ? '분석 레시피' : '방법론 참고자료';
  body.replaceChildren(el('h2', item.title), el('p', [item.source, item.published].filter(Boolean).join(' · ')));
  matchSummary(body, item, true);
  const tags = el('div', null, 'card-foot'); (item.question_types || []).forEach(t => tags.append(el('span', t + ' ' + (state.catalog.question_types[t]?.name || ''), 'tag'))); body.append(tags);
  body.append(el('h3', '사례 소개'), el('p', item.case_summary || item.summary || ''));
  if (kind === 'recipes') {
    const recipe = item.recipe || {};
    if (recipe.when_to_use) body.append(el('h3', '이럴 때 사용해요'), el('p', recipe.when_to_use));
    listSection(body, '필요한 데이터와 준비', recipe.required_inputs);
    listSection(body, '분석 진행 순서', recipe.steps, true);
    listSection(body, '검증할 사항', recipe.validation);
    listSection(body, '원문에서 확인한 근거', item.evidence);
    listSection(body, '적용할 때 주의할 점', recipe.outputs_and_cautions?.cautions);
  } else {
    listSection(body, '다른 분석에 적용할 절차', item.reuse_steps, true);
    if (item.limitations) body.append(el('h3', '자료의 한계'), el('p', item.limitations));
  }
  try { const u = new URL(item.source_url); if (u.protocol === 'https:' || u.protocol === 'http:') { const a = el('a', '원문에서 자세히 보기 ↗'); a.href = u.href; a.target = '_blank'; a.rel = 'noopener noreferrer'; body.append(a); } } catch (_) {}
  dialog.showModal();
}
function card(item, kind, index) {
  const button = el('button', null, 'card'); button.type = 'button';
  const head = el('div', null, 'card-head'); head.append(el('span', kind === 'recipes' ? '분석 레시피' : '방법론 참고자료', 'pill' + (kind === 'references' ? ' ref' : '')), el('span', String(index + 1).padStart(2, '0'), 'card-num'));
  button.append(head, el('h4', item.title), el('p', item.case_summary || item.summary || ''));
  matchSummary(button, item);
  if (item.review_status === 'model_consensus') button.append(el('p', '두 모델 합의 · 사람 개별 검토 전', 'card-source'));
  const foot = el('div', null, 'card-foot'); (item.question_types || []).slice(0, 3).forEach(t => foot.append(el('span', t, 'tag'))); foot.append(el('span', item.source || '', 'card-source')); button.append(foot);
  button.addEventListener('click', () => detail(item, kind)); return button;
}
function render() {
  const groups = state.tab === 'all' ? ['recipes', 'references'] : [state.tab];
  const result = groups.flatMap(kind => state[kind].map(item => ({item, kind})));
  const cards = $('#cards'); cards.replaceChildren(...result.map(({item, kind}, i) => card(item, kind, i)));
  $('#empty').hidden = result.length !== 0 || groups.some(kind => state.failures.includes(kind));
  $('#all-count').textContent = state.recipes.length + state.references.length; $('#recipe-count').textContent = state.recipes.length; $('#reference-count').textContent = state.references.length;
  $('#result-title').textContent = state.query ? '“' + state.query + '” 검색 결과' : (state.tab === 'recipes' ? '분석 레시피' : state.tab === 'references' ? '방법론 참고자료' : '전체 자료');
  $('#result-count').textContent = '총 ' + result.length + '개 자료';
  document.querySelectorAll('.tab').forEach(tab => { const active = tab.dataset.tab === state.tab; tab.classList.toggle('active', active); tab.setAttribute('aria-pressed', String(active)); });
}
function showNotice(message, error = false) { const n = $('#notice'); n.hidden = !message; n.textContent = message || ''; n.classList.toggle('error', error); }
async function run() {
  const serial = ++state.serial; state.query = $('#query').value.trim(); state.type = $('#type-filter').value;
  if (!state.catalog) return;
  showNotice(''); state.failures = [];
  if (!state.query) {
    for (const kind of ['recipes', 'references']) state[kind] = state.catalog[kind].filter(r => !state.type || (r.question_types || []).includes(state.type));
    render(); return;
  }
  $('#result-count').textContent = '검색 중입니다.';
  try {
    const params = new URLSearchParams({q: state.query}); if (state.type) params.set('type', state.type);
    const response = await fetch('/api/search?' + params); const data = await response.json(); if (!response.ok) throw new Error(data.error || '검색에 실패했습니다.');
    if (serial !== state.serial) return;
    const errors = [];
    for (const kind of ['recipes', 'references']) { const source = data.sources[kind]; state[kind] = source.status === 'ok' ? source.data.results : []; if (source.status !== 'ok') errors.push(kind === 'recipes' ? '레시피' : '참고자료'); }
    state.failures = Object.keys(data.sources).filter(kind => data.sources[kind].status !== 'ok');
    if (errors.length) showNotice(errors.join('·') + ' 검색에 실패했습니다. 자료가 없다는 뜻은 아닙니다.', true);
    else showNotice(data.search_mode === 'local_semantic' ? '로컬 의미 검색 결과입니다. 관련성을 확인해 주세요. 종류별 최대 5개를 표시합니다.' : '검색 결과는 관련성 확인이 필요합니다. 저장된 자료 중 종류별 최대 5개를 표시합니다.');
    render();
    if (errors.length && !state.recipes.length && !state.references.length) $('#empty').hidden = true;
  } catch (error) { if (serial !== state.serial) return; state.recipes = []; state.references = []; render(); $('#empty').hidden = true; showNotice('검색을 완료하지 못했습니다. ' + error.message, true); }
}
$('#search-form').addEventListener('submit', event => { event.preventDefault(); run(); });
$('#open-criteria').addEventListener('click', () => { renderCriteriaTypes(); $('#criteria').showModal(); });
$('#close-criteria').addEventListener('click', () => $('#criteria').close());
$('#type-filter').addEventListener('change', run);
document.querySelectorAll('.tab').forEach(tab => tab.addEventListener('click', () => { state.tab = tab.dataset.tab; render(); }));
document.querySelectorAll('[data-suggestion]').forEach(button => button.addEventListener('click', () => { $('#query').value = button.textContent.trim(); $('#type-filter').value = ''; state.tab = 'all'; run(); }));
$('#reset').addEventListener('click', () => { $('#query').value = ''; $('#type-filter').value = ''; state.tab = 'all'; run(); });
$('#close-detail').addEventListener('click', () => $('#detail').close());
for (const dialog of [$('#detail'), $('#criteria')]) {
  let pressedBackdrop = false;
  const outside = event => {
    const bounds = dialog.getBoundingClientRect();
    return event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom;
  };
  dialog.addEventListener('pointerdown', event => { pressedBackdrop = event.target === dialog && outside(event); });
  dialog.addEventListener('click', event => {
    if (pressedBackdrop && event.target === dialog && outside(event)) dialog.close();
    pressedBackdrop = false;
  });
  dialog.addEventListener('close', () => { pressedBackdrop = false; });
}
(async () => { try { const response = await fetch('/api/catalog'); const data = await response.json(); if (!response.ok) throw new Error(data.error); state.catalog = data; renderCriteriaTypes(); const used = new Set([...data.recipes, ...data.references].flatMap(x => x.question_types || [])); Object.entries(data.question_types).filter(([code]) => used.has(code)).forEach(([code, item]) => { const option = el('option', code + ' · ' + item.name); option.value = code; $('#type-filter').append(option); }); await run(); } catch (error) { $('#result-count').textContent = '자료를 불러오지 못했습니다.'; showNotice('라이브러리를 불러오지 못했습니다. ' + error.message, true); } })();
