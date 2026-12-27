"""사람이 승인한 방법론 참고자료를 레시피와 별도로 검색한다."""
from __future__ import annotations

from pathlib import Path
from library_audit import read_records
from settings import is_public_release
from typing import Any

from recipe_search import QUESTION_CODE_RE, _specific_terms, _tokens, load_question_types

ROOT = Path(__file__).resolve().parents[1]
REFERENCES_PATH = ROOT / "data" / "references" / "references.jsonl"


def load_references():
    if not REFERENCES_PATH.exists() and not is_public_release(ROOT):
        raise FileNotFoundError("참고자료 파일을 찾을 수 없습니다")
    return [record for record in read_records(REFERENCES_PATH)
            if record.get("review_status") == "사용자 승인" and record.get("category") == "방법론 참고자료"]


def search_references(question: str, question_types: list[str] | None = None, limit: int = 3) -> dict[str, Any]:
    query = question.strip()
    if not query:
        raise ValueError("분석 질문을 입력해야 합니다")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
        raise ValueError("limit은 1부터 5 사이의 정수여야 합니다")
    requested = sorted(set(code.upper() for code in (question_types or QUESTION_CODE_RE.findall(query))))
    invalid = sorted(set(requested) - set(load_question_types()))
    if invalid:
        raise ValueError("알 수 없는 질문 유형 코드: " + ", ".join(invalid))
    terms = _tokens(query)
    ranked = []
    for record in load_references():
        hits = set(record.get("question_types", [])) & set(requested)
        if requested and not hits:
            continue
        searchable = " ".join([record.get("title", ""), record.get("summary", ""), *record.get("keywords", [])])
        if "이탈" in terms and "이탈" not in _tokens(searchable):
            continue
        matches = sorted(terms & _tokens(searchable))
        specific_terms = _specific_terms(terms)
        if specific_terms and not (specific_terms & set(matches)):
            continue
        score = len(matches) + 2 * len(hits)
        if score:
            result = {k: v for k, v in record.items() if k != "keywords"}
            result["matched_terms"] = matches
            ranked.append((score, record["id"], result))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    results = [item[2] for item in ranked[:limit]]
    return {"question": query, "requested_question_types": requested, "results": results,
            "notice": "방법론 참고자료이며 정량 성과가 검증된 레시피와 구분해야 합니다." if results
            else "참고자료 검색 결과가 없습니다. 검색 실패가 자료 부재를 증명하지는 않습니다."}
