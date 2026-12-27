"""Validated partial-evidence receipt and deterministic final-output adapter.

The digest detects accidental mutation; it is not authentication or fact checking.
Only a client's trusted tool event should feed OutputGuard.observe.
No model, network, filesystem or cross-turn conversation history is used here.
"""
from collections import OrderedDict
from copy import deepcopy
import hashlib
import hmac
import json
import re
import threading
import time
from urllib.parse import quote, urlsplit


RENDER_TOOL = 'mcp__analysis_recipe__render_research_answer'
BEGIN_TOOL = 'mcp__analysis_recipe__begin_library_research'
KINDS = {'recipes': '레시피', 'references': '방법론 참고자료', 'web': '웹 검색 발췌문'}
MAX_BYTES = 131072
MAX_ENVELOPE_BYTES = 4 * 1024 * 1024


def _text(value, maximum=4000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError('근거 보존 정보의 문자열이 올바르지 않습니다')
    return value


def _url(value):
    _text(value)
    parsed = urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
            or parsed.password or any(ord(c) < 33 for c in value)):
        raise ValueError('근거 보존 정보의 출처 주소가 올바르지 않습니다')
    return value


def _digest(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode('utf-8')).hexdigest()


def build_contract(search_id, sources, decisions):
    """Create a small, self-contained receipt from the reviewed source manifest."""
    _text(search_id, 500)
    if not isinstance(sources, list) or not isinstance(decisions, list):
        raise ValueError('출처와 판단 목록이 필요합니다')
    manifest = []
    for source in sources:
        if source.get('kind') not in KINDS:
            raise ValueError('알 수 없는 출처 종류입니다')
        manifest.append({'id': _text(source.get('id'), 500),
            'title': _text(source.get('title')), 'source_url': _url(source.get('source_url')),
            'kind': source['kind']})
    ids = [s['id'] for s in manifest]
    if len(set(ids)) != len(ids):
        raise ValueError('출처 ID가 중복되었습니다')
    partials = []
    for row in decisions:
        if not isinstance(row.get('relevant'), bool):
            raise ValueError('부분 자료의 관련성 판단이 필요합니다')
        if row['relevant']:
            if row.get('id') not in ids or any(p['id'] == row['id'] for p in partials):
                raise ValueError('부분 자료의 출처가 없거나 중복되었습니다')
            partials.append({'id': row['id'], 'contribution': _text(row.get('contribution')),
                             'not_covered': _text(row.get('not_covered'))})
    payload = {'version': 1, 'search_id': search_id, 'sources': manifest, 'partials': partials}
    if len(json.dumps(payload).encode('utf-8')) > MAX_BYTES:
        raise ValueError('근거 보존 정보가 너무 큽니다')
    return dict(payload, digest=_digest(payload))


def _validated(contract):
    if not isinstance(contract, dict) or set(contract) != {'version', 'search_id', 'sources', 'partials', 'digest'}:
        raise ValueError('지원하지 않는 근거 보존 정보입니다')
    if type(contract['version']) is not int or contract['version'] != 1:
        raise ValueError('지원하지 않는 근거 보존 버전입니다')
    if not isinstance(contract['partials'], list):
        raise ValueError('부분 자료 목록이 필요합니다')
    rebuilt = build_contract(contract['search_id'], contract['sources'],
        [dict(row, relevant=True) for row in contract['partials']])
    if contract != rebuilt or not hmac.compare_digest(str(contract['digest']), rebuilt['digest']):
        raise ValueError('근거 보존 정보가 변경되었습니다')
    return rebuilt


def _md(value):
    value = re.sub(r'\s+', ' ', value).strip()
    return re.sub(r'([\\`*{}\[\]()<>_!#|])', r'\\\1', value)


def provenance_markdown(contract):
    contract = _validated(contract)
    if not contract['partials']:
        return ''
    sources = {s['id']: s for s in contract['sources']}
    lines = ['부분 자료의 활용 범위·한계·출처', '',
             '아래는 검토한 부분 자료의 기여와 미충족 범위입니다. 새 적용 제안이 원문의 검증 결과를 뜻하지는 않습니다.']
    for partial in contract['partials']:
        source = sources[partial['id']]
        url = quote(source['source_url'], safe=':/?#=&%+~@,;')
        lines.extend(['', f"- [{_md(source['title'])}]({url}) — {KINDS[source['kind']]}",
            f"  - 활용 범위: {_md(partial['contribution'])}",
            f"  - 한계: {_md(partial['not_covered'])}"])
    other = [s for s in contract['sources'] if s['id'] not in {p['id'] for p in contract['partials']}]
    if other:
        lines.extend(['', '함께 사용한 출처'])
        for source in other:
            url = quote(source['source_url'], safe=':/?#=&%+~@,;')
            lines.append(f"- [{_md(source['title'])}]({url}) — {KINDS[source['kind']]}")
    return '\n'.join(lines)


def ensure_provenance(answer, contract):
    """Preserve the rewritten body and append the canonical receipt, once."""
    if not isinstance(answer, str):
        raise ValueError('답변은 문자열이어야 합니다')
    footer = provenance_markdown(contract)
    if not footer or footer in answer:
        return answer
    return replace_source_footer(answer, contract, footer)


def replace_source_footer(answer, contract, footer):
    """Replace only a trailing source-only list; never remove analysis prose or unknown links."""
    contract = _validated(contract)
    urls = {quote(s['source_url'], safe=':/?#=&%+~@,;') for s in contract['sources']}
    urls.update(s['source_url'] for s in contract['sources'])
    heading = list(re.finditer(r'(?m)^(?:#{1,6}[^\S\n]*)?(?:출처|참고[^\S\n]*자료|참고한[^\S\n]*자료)[^\S\n]*(?:[:：][^\S\n]*(?P<inline>[^\n]*))?[^\S\n]*$', answer))
    if heading:
        start = heading[-1].start()
        tail = ((heading[-1].group('inline') or '') + '\n' + answer[heading[-1].end():]).strip()
        rows = [r.strip() for r in tail.splitlines() if r.strip()]
        # Only title/link/type source rows are replaceable. Contribution/limits and body are not.
        pattern = r'^(?:[-*]\s*)?\[[^\]\n]+\]\((https?://[^\s)]+)\)(?:\s*[—–-]\s*(?:레시피|방법론 참고자료|웹 검색 발췌문))?$'
        parsed = [re.fullmatch(pattern, row) for row in rows]
        if rows and all(m and m.group(1) in urls for m in parsed):
            return answer[:start].rstrip() + '\n\n' + footer
    return answer + '\n\n' + footer


def sources_markdown(contract):
    """Canonical source list for final checks without selected partial material."""
    contract = _validated(contract)
    lines = []
    for source in contract['sources']:
        url = quote(source['source_url'], safe=':/?#=&%+~@,;')
        lines.append(f"- [{_md(source['title'])}]({url}) — {KINDS[source['kind']]}")
    return '출처\n\n' + '\n'.join(lines) if lines else ''


def _tool_body(value):
    """Bounded JSON wrappers only. Never interpret an answer body as a receipt."""
    for _ in range(6):
        if isinstance(value, str):
            if len(value.encode('utf-8')) > MAX_ENVELOPE_BYTES:
                raise ValueError('도구 응답이 너무 큽니다')
            value = json.loads(value)
        elif isinstance(value, dict):
            if value.get('error') or value.get('isError'):
                raise ValueError('성공하지 않은 도구 응답입니다')
            if 'provenance_contract' in value or 'search_id' in value:
                return value
            if 'result' in value:
                value = value['result']
            elif 'structuredContent' in value:
                value = value['structuredContent']
            elif isinstance(value.get('content'), list) and len(value['content']) == 1:
                value = value['content'][0].get('text')
            else:
                return None
        else:
            return None
    raise ValueError('도구 응답의 중첩이 너무 깊습니다')


class OutputGuard:
    """Hermes native hooks: memory-only receipts isolated by session AND turn."""
    def __init__(self, *, ttl=3600, capacity=128, clock=time.monotonic):
        self.ttl, self.capacity, self.clock = ttl, capacity, clock
        self._pending = OrderedDict()
        self._lock = threading.Lock()

    def _prune(self):
        now = self.clock()
        for key, (created, _) in list(self._pending.items()):
            if now - created > self.ttl:
                self._pending.pop(key, None)
        while len(self._pending) > self.capacity:
            self._pending.popitem(last=False)

    def observe(self, *, tool_name, args=None, result=None, session_id='', turn_id='', status=None, **unused):
        # Filter BEFORE looking at tool arguments/results (other tools may contain secrets).
        if tool_name not in (BEGIN_TOOL, RENDER_TOOL) or not session_id or not turn_id:
            return
        key = (session_id, turn_id)
        with self._lock:
            self._prune()
            known = list(self._pending[key][1]['search_ids']) if key in self._pending else []
            if key in self._pending:
                # A new search/render invalidates the receipt, not the known successful flows.
                self._pending[key][1]['contract'] = None
            if status != 'ok' or not isinstance(args, dict):
                return
            try:
                body = _tool_body(result)
                if body is None:
                    return
                if tool_name == BEGIN_TOOL:
                    search_id = _text(body.get('search_id'), 500)
                    known = [sid for sid in known if sid != search_id] + [search_id]
                    self._pending[key] = (self.clock(), {'search_ids': known[-32:], 'contract': None})
                    self._prune()
                    return
                active = self._pending.get(key)
                if active is None:
                    return
                contract = _validated(body.get('provenance_contract'))
                if (args.get('search_id') != contract['search_id']
                        or contract['search_id'] not in active[1]['search_ids'] or not contract['partials']):
                    return
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                return
            self._pending[key] = (self.clock(), {'search_ids': active[1]['search_ids'], 'contract': deepcopy(contract)})
            self._prune()

    def transform(self, *, response_text, session_id='', turn_id='', **unused):
        with self._lock:
            self._prune()
            receipt = self._pending.pop((session_id, turn_id), None)
        if (receipt is None or receipt[1]['contract'] is None
                or not isinstance(response_text, str) or not response_text):
            return None
        revised = ensure_provenance(response_text, receipt[1]['contract'])
        return revised if revised != response_text else None
