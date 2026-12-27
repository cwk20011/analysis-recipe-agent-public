#!/usr/bin/env python3
"""Validate the curated recipe JSONL and render its Markdown files."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
import yaml


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from recipe_approvals import ensure_approved  # noqa: E402
from recipe_adaptation import RECIPE_USE_NOTE  # noqa: E402
from settings import is_public_release  # noqa: E402
DATA_PATH = ROOT / "data" / "recipes" / "recipes.jsonl"
OUTPUT_DIR = ROOT / "docs" / "recipes"
if not is_public_release(ROOT):
    from operations_policy import OPERATIONS_CONSENSUS_LABEL as CONSENSUS_LABEL  # noqa: E402
    from operations_policy import REQUIRED_LEGACY_RECIPE_IDS as EXPECTED_IDS  # noqa: E402
else:
    EXPECTED_IDS = set()
    CONSENSUS_LABEL = '두 모델 후보 합의와 원문 확인을 거쳐 수록'
RECIPE_KEYS = {
    "when_to_use",
    "required_inputs",
    "steps",
    "validation",
    "outputs_and_cautions",
}
_types = yaml.safe_load((ROOT / "config" / "question_types.yaml").read_text(encoding="utf-8"))
TYPE_NAMES = {item["id"]: item["name"] for group in ("analyst", "data_scientist") for item in _types[group]}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def validate_records(records: list[dict[str, Any]]) -> None:
    ids = [record.get("id") for record in records]
    require(len(ids) == len(set(ids)), "중복 ID가 있습니다")
    require(EXPECTED_IDS.issubset(ids), "기존에 사람이 수록한 8편이 누락되었습니다")
    ensure_approved(records)

    for record in records:
        validate_recipe_record(record)


def validate_recipe_record(record: dict[str, Any]) -> None:
    """Check recipe structure independently of publication approval."""
    case_id = record["id"]
    for key in (
        "source",
        "source_url",
        "published",
        "title",
        "case_summary",
        "approach",
        "evidence",
        "question_types",
        "recipe",
    ):
        require(key in record, f"{case_id}: 필수 필드 {key} 누락")
    require(record["source_url"].startswith("https://"), f"{case_id}: HTTPS 출처 URL 필요")
    require(bool(record["title"].strip()), f"{case_id}: 제목이 비어 있습니다")
    require(bool(record["case_summary"].strip()), f"{case_id}: 사례 요약이 비어 있습니다")
    require(isinstance(record["approach"], list) and record["approach"], f"{case_id}: approach는 비어 있지 않은 배열이어야 합니다")
    require(isinstance(record["evidence"], list) and record["evidence"], f"{case_id}: evidence는 비어 있지 않은 배열이어야 합니다")
    require(isinstance(record["question_types"], list) and record["question_types"], f"{case_id}: question_types는 비어 있지 않은 배열이어야 합니다")
    require(set(record["question_types"]).issubset(TYPE_NAMES), f"{case_id}: 등록되지 않은 질문 유형이 있습니다")
    require(set(record["recipe"]) == RECIPE_KEYS, f"{case_id}: recipe는 정해진 다섯 항목이어야 합니다")

    recipe = record["recipe"]
    for key in ("required_inputs", "steps", "validation"):
        require(isinstance(recipe[key], list) and recipe[key], f"{case_id}: recipe.{key}는 비어 있지 않은 배열이어야 합니다")
        require(all(isinstance(item, str) and item.strip() for item in recipe[key]), f"{case_id}: recipe.{key}에 빈 값이 있습니다")
    require(isinstance(recipe["when_to_use"], str) and recipe["when_to_use"].strip(), f"{case_id}: recipe.when_to_use가 비어 있습니다")
    outputs = recipe["outputs_and_cautions"]
    require(set(outputs) == {"outputs", "cautions"}, f"{case_id}: outputs_and_cautions는 outputs/cautions로 구성해야 합니다")
    for key in ("outputs", "cautions"):
        require(isinstance(outputs[key], list) and outputs[key], f"{case_id}: outputs_and_cautions.{key}는 비어 있지 않은 배열이어야 합니다")
        require(all(isinstance(item, str) and item.strip() for item in outputs[key]), f"{case_id}: outputs_and_cautions.{key}에 빈 값이 있습니다")

    for item in record["evidence"]:
        require(set(item) == {"claim", "context"}, f"{case_id}: evidence 항목은 claim/context를 가져야 합니다")
        require(item["claim"].strip() and item["context"].strip(), f"{case_id}: evidence 항목이 비어 있습니다")

def bullet_list(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def render_case(record: dict[str, Any]) -> str:
    recipe = record["recipe"]
    type_names = [f"{code} {TYPE_NAMES.get(code, '이름 미등록')}" for code in record["question_types"]]
    evidence = "\n\n".join(
        f"- **{item['claim']}**\n  - 맥락: {item['context']}" for item in record["evidence"]
    )
    return f"""# {record['title']}

- **사례 ID:** `{record['id']}`
- **출처:** {record['source'].title()} · {record['published']}
- **원문:** [{record['title']}]({record['source_url']})
- **질문 유형:** {', '.join(type_names)}{chr(10) + '- **검토 상태:** ' + CONSENSUS_LABEL if record.get('review_status') == 'model_consensus' else ''}

## 사례 요약

{record['case_summary']}

## 사례에서 한 일

{bullet_list(record['approach'])}

## 원문에서 확인한 근거

{evidence}

## 재사용 레시피

{RECIPE_USE_NOTE}

### 언제 쓰는가

{recipe['when_to_use']}

### 필요한 입력

{bullet_list(recipe['required_inputs'])}

### 진행 단계

""" + "\n".join(f"{index}. {step}" for index, step in enumerate(recipe["steps"], 1)) + f"""

### 검증 방법

{bullet_list(recipe['validation'])}

### 산출물

{bullet_list(recipe['outputs_and_cautions']['outputs'])}

### 적용 시 주의

{bullet_list(recipe['outputs_and_cautions']['cautions'])}

## 적용 범위

사례의 수치와 결과는 공개된 원문에 보고된 내용이다. 위 레시피의 일반화된 단계는 다른 데이터와 제품에 적용하기 위한 제안이며, 원문에서 실제로 수행한 사실과 구분한다.
"""


def render_index(records: list[dict[str, Any]]) -> str:
    rows = []
    for record in sorted(records, key=lambda item: (item["source"], item["published"], item["id"])):
        types = ", ".join(record["question_types"])
        rows.append(f"| [{record['title']}]({record['id']}.md) | {record['source'].title()} | {types} | {record['published']} |")
    return f"""# 분석 사례 레시피

공개 글 {len(records)}편의 사례와 재사용 절차를 정리했다. 사람의 개별 승인과 사용자가 허용한 두 모델 합의 수록은 각 사례와 승인 기록에서 구분한다.

| 사례 | 출처 | 질문 유형 | 게시일 |
|---|---|---|---|
""" + "\n".join(rows) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="생성 파일을 쓰지 않고 현재 내용과 비교")
    args = parser.parse_args()

    try:
        records = [] if is_public_release(ROOT) and not DATA_PATH.exists() else [
            json.loads(line) for line in DATA_PATH.read_text(encoding="utf-8").splitlines() if line.strip()
        ]
        validate_records(records)
        expected_files = {f"{record['id']}.md": render_case(record) for record in records}
        expected_files["index.md"] = render_index(records)

        if args.check:
            mismatches = [name for name, content in expected_files.items() if not (OUTPUT_DIR / name).is_file() or (OUTPUT_DIR / name).read_text(encoding="utf-8") != content]
            if mismatches:
                print("생성 내용이 오래되었거나 없습니다: " + ", ".join(mismatches), file=sys.stderr)
                return 1
            print(f"확인 완료: JSONL {len(records)}건, Markdown {len(expected_files)}개가 최신 상태입니다.")
            return 0

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        for name, content in expected_files.items():
            (OUTPUT_DIR / name).write_text(content, encoding="utf-8", newline="\n")
        print(f"생성 완료: JSONL {len(records)}건 → {OUTPUT_DIR.relative_to(ROOT)} ({len(expected_files)}개 Markdown 파일)")
        return 0
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(f"레시피 생성 실패: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
