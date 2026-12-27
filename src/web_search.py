"""키 없이 Exa MCP를 호출한다. 검색 발췌문은 원문 확인과 구분한다."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit

from fastmcp import Client


def valid_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (parts.scheme in {'http', 'https'} and bool(parts.hostname)
                and not parts.username and not parts.password
                and not re.search(r'[\s<>"\\]', url))
    except (ValueError, TypeError):
        return False


def parse_results(text: str) -> list[dict]:
    # Exa 텍스트 응답: Title / URL / Published / Author / Highlights.
    matches = list(re.finditer(r'^Title: ([^\n]+)\nURL: (https?://[^\s]+)', text, re.MULTILINE))
    results = []
    seen = set()
    for i, match in enumerate(matches):
        title, url = match.groups()
        if not valid_url(url) or url in seen:
            continue
        seen.add(url)
        block = text[match.end():matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        excerpt = block.split('Highlights:', 1)[-1].strip().removesuffix('---').strip()
        results.append({'id': 'web:' + hashlib.sha256(url.encode()).hexdigest()[:16],
                        'title': title.strip(), 'source_url': url, 'excerpt': excerpt[:3000],
                        'retrieval_state': 'search_excerpt'})
    return results[:5]


async def search_web(query: str) -> list[dict]:
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
        raise ValueError('웹 검색어는 1~500자로 입력하세요')
    async with Client('https://mcp.exa.ai/mcp', timeout=25) as client:
        result = await client.call_tool('web_search_exa', {
            'query': query.strip(), 'numResults': 5,
            'objective': 'Find original public analysis case studies. Distinguish actual results, simulations and vendor claims; provide original URLs.'})
        if result.is_error:
            raise RuntimeError('외부 검색 제공자가 오류를 반환했습니다')
        text = '\n'.join(block.text for block in result.content if block.type == 'text')
        records = parse_results(text)
        # 형식을 해석하지 못한 응답을 결과 없음으로 오인하지 않는다.
        if text.strip() and not records:
            raise RuntimeError('외부 검색 응답 형식을 확인할 수 없습니다')
        return records
