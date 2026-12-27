"""Search the curated recipe library without calling a model or external service."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from recipe_approvals import ensure_approved
from settings import is_public_release


ROOT = Path(__file__).resolve().parents[1]
RECIPES_PATH = ROOT / "data" / "recipes" / "recipes.jsonl"
QUESTION_TYPES_PATH = ROOT / "config" / "question_types.yaml"
TOKEN_RE = re.compile(r"[a-z0-9]+|[가-힣]+", re.IGNORECASE)
QUESTION_CODE_RE = re.compile(r"\b[AD]\d{2}\b", re.IGNORECASE)
KOREAN_PARTICLES = (
    "에게서", "으로부터", "에게", "에서", "으로", "까지", "부터", "처럼", "보다",
    "께서", "한테", "은", "는", "이", "가", "을", "를", "에", "로", "와", "과",
    "도", "만", "의", "께",
)
# 검색에서 주제 구분력이 약한 일반 분석어. 상세 주제가 함께 있으면
# 이런 단어만 일치하는 결과를 제거한다.
GENERIC_TERMS = {"실험", "테스트", "testing", "experiment", "experiments", "처리", "평가",
                 "검증", "개선", "방법론", "방법", "활용", "분석", "사례", "모델", "결과"}
ALIASES = {"유저": "사용자", "이용자": "사용자", "사용자들": "사용자", "유저들": "사용자"}

STOPWORDS = {
    "어떻게", "무엇", "무엇을", "왜", "경우", "관련", "대한", "대해", "위해", "통해",
    "있다", "있을", "있는", "없다", "없는", "하다", "하는", "했다", "하고", "되다",
    "되는", "됐다", "그리고", "또는", "하지만", "정도", "정말", "좀", "수", "것",
    "때", "후", "전", "방법", "사례", "알려", "알려줘", "보여", "궁금", "분석",
    "위한", "있을까", "만들", "레시피", "원문", "주의점", "찾아줘",
}


def _tokens(value: str) -> set[str]:
    terms: set[str] = set()
    for token in TOKEN_RE.findall(value.lower()):
        if token.isascii():
            normalized = token
        else:
            normalized = token
            for particle in KOREAN_PARTICLES:
                if normalized.endswith(particle) and len(normalized) - len(particle) >= 2:
                    normalized = normalized[: -len(particle)]
                    break
        normalized = ALIASES.get(normalized, normalized)
        if len(normalized) >= 2 and normalized not in STOPWORDS:
            terms.add(normalized)
    return terms


def _specific_terms(terms: set[str]) -> set[str]:
    return {term for term in terms if term not in GENERIC_TERMS and not QUESTION_CODE_RE.fullmatch(term)}


def _has_quasi_method(text: str) -> bool:
    explicit = r"준\s*실험|quasi[ -]?experiment|자연\s*실험|natural experiment|이중차분|차분의 차분|difference[ -]in[ -]differences|회귀불연속|regression discontinuity"
    if re.search(explicit, text, re.IGNORECASE):
        return True
    # AIPW는 무작위 실험에도 쓸 수 있으므로 관측자료라는 근거가 함께 있어야 한다.
    return bool(re.search(r"(?<![a-z0-9])AIPW(?![a-z0-9])|augmented inverse propensity", text, re.IGNORECASE)
                and re.search(r"관측\s*(?:자료|데이터)|관찰\s*(?:자료|데이터)|observational", text, re.IGNORECASE))


def load_records() -> list[dict[str, Any]]:
    if not RECIPES_PATH.exists() and is_public_release(ROOT):
        return []
    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(RECIPES_PATH.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{RECIPES_PATH}:{line_number}: JSON 해석 실패: {exc.msg}") from exc
        if not isinstance(record, dict) or not record.get("id"):
            raise ValueError(f"{RECIPES_PATH}:{line_number}: 사례 ID가 없는 레코드")
        records.append(record)
    ensure_approved(records)
    return records


def load_question_types() -> dict[str, dict[str, str]]:
    data = yaml.safe_load(QUESTION_TYPES_PATH.read_text(encoding="utf-8")) or {}
    result: dict[str, dict[str, str]] = {}
    for axis in ("analyst", "data_scientist"):
        for item in data.get(axis, []):
            code = item["id"].upper()
            result[code] = {"name": item["name"], "description": item.get("desc", "")}
    return result


def list_question_types() -> list[dict[str, Any]]:
    counts: Counter[str] = Counter(
        code for record in load_records() for code in record.get("question_types", [])
    )
    types = load_question_types()
    return [
        {"id": code, "name": types.get(code, {}).get("name", "이름 미등록"), "recipe_count": count}
        for code, count in sorted(counts.items())
    ]


def get_recipe(recipe_id: str) -> dict[str, Any] | None:
    wanted = recipe_id.strip()
    if not wanted:
        raise ValueError("사례 ID를 입력해야 합니다")
    return next((record for record in load_records() if record["id"] == wanted), None)


def _inferred_types(question: str, types: dict[str, dict[str, str]]) -> list[str]:
    query_terms = _tokens(question)
    scored: list[tuple[int, str]] = []
    for code, metadata in types.items():
        type_terms = _tokens(metadata["name"] + " " + metadata["description"])
        overlap = len(query_terms & type_terms)
        if overlap:
            scored.append((overlap, code))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], item[1]))
    top_score = scored[0][0]
    # 유형명 자체와 일치하는 표현은 상위 유형과 함께 살린다. 예를 들어
    # '실험 ... 검증'은 D01 설명과 A02 유형명 모두를 가리킬 수 있다.
    return [code for score, code in scored
            if score == top_score or query_terms & _tokens(types[code]["name"])][:3]


def _weighted_terms(record: dict[str, Any]) -> dict[str, float]:
    weights: dict[str, float] = {}

    def add(value: str, weight: float) -> None:
        for term in _tokens(value):
            weights[term] = max(weights.get(term, 0.0), weight)

    add(record.get("title", ""), 4.0)
    add(record.get("case_summary", ""), 3.0)
    for item in record.get("approach", []):
        add(item, 2.0)
    for item in record.get("evidence", []):
        add(item.get("claim", ""), 2.0)
        add(item.get("context", ""), 1.5)

    recipe = record.get("recipe", {})
    add(recipe.get("when_to_use", ""), 2.0)
    for key in ("required_inputs", "steps", "validation"):
        for item in recipe.get(key, []):
            add(item, 1.0)
    outputs = recipe.get("outputs_and_cautions", {})
    for key in ("outputs", "cautions"):
        for item in outputs.get(key, []):
            add(item, 0.75)
    return weights


def search_recipes(
    question: str,
    question_types: list[str] | None = None,
    limit: int = 3,
) -> dict[str, Any]:
    query = question.strip()
    if not query:
        raise ValueError("분석 질문을 입력해야 합니다")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
        raise ValueError("limit은 1부터 5 사이의 정수여야 합니다")

    types = load_question_types()
    explicit_types = [code.upper() for code in (question_types or [])]
    if not explicit_types:
        explicit_types = [code.upper() for code in QUESTION_CODE_RE.findall(query)]
    invalid = sorted(set(explicit_types) - set(types))
    if invalid:
        raise ValueError("알 수 없는 질문 유형 코드: " + ", ".join(invalid))
    explicit_types = sorted(set(explicit_types))

    inferred_types = [] if explicit_types else _inferred_types(query, types)
    query_terms = _tokens(query)
    records = load_records()
    # 질문 유형명에 있는 핵심 단어가 둘 이상 일치하고 그 유형이 미수록이면,
    # 관련성이 낮은 다른 유형으로 대체하지 않는다. 단어 하나만 일치하는
    # 모호한 유형 추론은 이 제한을 적용하지 않는다.
    missing_strong_type = None
    if inferred_types:
        primary = inferred_types[0]
        name_overlap = query_terms & _tokens(types[primary]["name"])
        if len(name_overlap) >= 2 and not any(primary in r.get("question_types", []) for r in records):
            missing_strong_type = primary
    # 구체적인 준실험 요청을 D01의 일반 무작위 실험과 같은 뜻으로 취급하지 않는다.
    # 표현이 문서에 없더라도 실제 준실험일 수 있으므로 빈 결과는 부재의 증명이 아니다.
    needs_quasi = bool(re.search(r"준\s*실험|quasi[ -]?experiment", query, re.IGNORECASE))
    ranked: list[tuple[float, str, dict[str, Any], list[str]]] = []

    for record in records:
        method_text = " ".join([record.get("title", ""), record.get("case_summary", ""),
                                *record.get("approach", [])])
        if needs_quasi:
            # 주의사항에만 언급된 기법을 실제 사용한 기법으로 보지 않는다.
            if not _has_quasi_method(method_text):
                continue
        if "이탈" in query_terms and "이탈" not in _tokens(method_text):
            continue
        record_types = {code.upper() for code in record.get("question_types", [])}
        matching_explicit = record_types & set(explicit_types)
        if explicit_types and not matching_explicit:
            continue
        weighted = _weighted_terms(record)
        if needs_quasi and _has_quasi_method(method_text):
            for term in query_terms & {"준실험", "인과추론", "quasi", "experiment"}:
                weighted.setdefault(term, 1.0)
        matched_terms = sorted(query_terms & weighted.keys())
        text_score = sum(weighted[term] for term in matched_terms)
        specific_terms = _specific_terms(query_terms)
        # 상세 주제가 있다면 "실험/평가" 등 일반어만 맞는 결과를 버린다.
        # 짧은 포괄적 질문의 경우 실제 사례 내용이 질문의 두 핵심어에
        # 직접 맞으면 미수록 유형이어도 관련 후보로 표시한다.
        if specific_terms and not (specific_terms & set(matched_terms)):
            continue
        direct_short = (not explicit_types and len(query_terms) == 2
                        and query_terms <= set(matched_terms)
                        and len(query_terms & _tokens(record.get("case_summary", ""))) >= 1)
        if missing_strong_type and not direct_short:
            continue
        type_hits = record_types & set(inferred_types)
        # 유형 추론이 틀릴 수 있다. 유형이 달라도 질문의 구체 표현 3개 이상이
        # 사례 내용에 강하게 겹치고 요약에도 포함되면 별도로 후보에 남긴다.
        # 명시적으로 지정한 유형은 위에서 강제하므로 이 예외를 적용하지 않는다.
        content_match = (len(matched_terms) >= 3 and text_score >= 6.0
                         and bool(set(matched_terms) & _tokens(record.get("case_summary", ""))))
        if inferred_types and not type_hits and not content_match and not direct_short:
            continue
        type_score = 5.0 * len(matching_explicit) if explicit_types else 2.0 * len(type_hits)
        score = text_score + type_score + (2.0 if content_match else 0.0)
        if score <= 0:
            continue

        reasons: list[str] = []
        if direct_short and not type_hits:
            reasons.append("질문의 표현이 사례 내용과 겹치는 관련 후보이며, 요청한 분석 유형과 완전히 일치한다는 뜻은 아니다.")
        if matching_explicit:
            reasons.append("요청한 질문 유형 " + ", ".join(sorted(matching_explicit)) + "에 해당한다.")
        elif type_hits:
            reasons.append("질문 표현과 사례의 질문 유형 " + ", ".join(sorted(type_hits)) + "이 일치한다.")
        if matched_terms:
            reasons.append("질문과 사례·레시피에 공통 표현이 있다: " + ", ".join(matched_terms[:5]) + ".")

        result = {
            "id": record["id"],
            "title": record["title"],
            "source": record["source"],
            "published": record["published"],
            "source_url": record["source_url"],
            "review_status": record.get("review_status", "human_approved"),
            "question_types": record["question_types"],
            "match_reasons": reasons,
            "case_summary": record["case_summary"],
            "evidence": record["evidence"],
            "recipe": record["recipe"],
        }
        ranked.append((score, record["published"], result, matched_terms))

    ranked.sort(key=lambda item: (-item[0], item[1] is None, item[1] or "", item[2]["id"]))
    results = [item[2] for item in ranked[:limit]]
    available_types = list_question_types()
    notice = None
    if not results:
        available = ", ".join(f"{item['id']} {item['name']}" for item in available_types)
        prefix = f"질문의 유형으로 추론된 {missing_strong_type} 사례가 아직 수록되지 않았다. " if missing_strong_type else ""
        if needs_quasi:
            prefix += "준실험 또는 관련 기법이 사례 설명에 명시된 결과를 찾지 못했다. 표현이 다르면 검색되지 않을 수 있다. "
        notice = prefix + "현재 레시피 라이브러리에서 일치하는 사례를 찾지 못했다. 수록 사례가 있는 유형은 " + available + "이다."

    return {
        "question": query,
        "requested_question_types": explicit_types,
        "inferred_question_types": inferred_types,
        "results": results,
        "notice": notice,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", help="자연어 분석 질문")
    parser.add_argument("--type", dest="question_types", action="append", help="질문 유형 코드; 여러 번 지정 가능")
    parser.add_argument("--limit", type=int, default=3, help="반환 건수 (1~5, 기본값 3)")
    parser.add_argument("--get", dest="recipe_id", help="사례 ID로 레시피 조회")
    parser.add_argument("--types", action="store_true", help="현재 레시피가 있는 질문 유형과 건수 조회")
    args = parser.parse_args()

    try:
        if args.types:
            output: Any = {"question_types": list_question_types()}
        elif args.recipe_id:
            record = get_recipe(args.recipe_id)
            if record is None:
                output = {"error": f"사례를 찾을 수 없다: {args.recipe_id}"}
            else:
                output = record
        elif args.question:
            output = search_recipes(args.question, args.question_types, args.limit)
        else:
            parser.error("질문, --get 사례 ID, --types 중 하나를 지정해야 합니다")
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, yaml.YAMLError) as exc:
        print(f"레시피 조회 실패: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
