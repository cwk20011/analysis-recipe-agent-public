"""선별기: data/raw/posts.jsonl 의 글을 심사 모델로 판정해 data/judgments/<모델 이름>.jsonl 에 추가한다.

- 현재 판정 기준은 prompts/judge.md (범위 + 필수 조건 3개 + 질문 유형 분류).
- 공개판의 심사 모델은 config/public_judges.yaml 에서 고른다. 호출 방식은 src/llm.py 가 맡는다.
- 모델이 근거로 인용한 문장이 원문에 실제로 있는지 코드가 확인한다(evidence_found).
  원문에 없는 인용으로 통과 판정을 받은 항목은 검토 필요로 낮춘다.
- 이미 판정한 글(같은 id)은 다시 판정하지 않는다. 오류가 난 글은 다음 실행에서 다시 판정한다.
- 이전 평가 표본을 보호하기 위해 새 글 ID를 명시해야 실행된다.
- 기본 평가 모드는 사람이 먼저 채점한 새 글만 평가한다. --screen 은 선정된 active 모델로 새 글을 운영 심사한다.

사용:
    python src/judge.py --judge judge-a --ids NEW_POST_ID
    python src/judge.py --judge judge-b --ids-file new_ids.txt
    python src/judge.py --show-prompt        # 호출 없이 첫 글의 프롬프트만 출력
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, ValidationError

import llm
from resource_monitor import PhysicalMemoryMonitor
from settings import is_public_release, load_judges

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "posts.jsonl"
OUT_DIR = ROOT / "data" / "judgments"
HUMAN_SHEET = ROOT / "data" / "review" / "manual_scoring_v4.csv"
FROZEN_BASELINES = ROOT / "data" / "review" / "baselines_v4"
# 판정 이력에 쓰는 기준 ID와 공개 프롬프트 경로는 별도로 관리한다.
# 합의 수록은 최신 원문과 프롬프트 해시도 대조한다.
#   judge_v1  2026-10-20 첫 기준
#   judge_v2  2026-10-21 시스템 성능·컴퓨팅 자원 비용 글을 범위 밖으로 분류, A07을 사업 운영으로 한정
#   judge_v3  2026-10-21 데이터 정합성(A04)·모델 변경의 지표 영향(A11)·측정 방법 개발(D02)을 범위 안으로 명시
#   judge_v4  2026-10-24 외부 데이터·방법 검증 시뮬레이션 허용, 후속 결정은 필수에서 제거,
#             범위·자격·유형 분류를 분리하고 candidate/exclude/needs_review 세 상태 사용
PROMPT_VERSION = "judge_v4"
PROMPT_FILE = Path("prompts/judge.md")
PROMPT = ROOT / PROMPT_FILE
MAX_CHARS = 40000
CONDITIONS = ("question", "evidence_basis", "numeric_result")


class Criterion(BaseModel):
    status: Literal["pass", "fail", "uncertain"]
    evidence: str = ""
    rationale: str = ""


class EvidenceBasis(Criterion):
    kind: Literal["company_data", "external_data", "method_simulation", "toy_example", "none", "uncertain"]


class ScopeVerdict(BaseModel):
    status: Literal["in_scope", "out_of_scope", "uncertain"]
    evidence: str = ""
    rationale: str = ""


class FollowUpAction(BaseModel):
    present: bool = False
    evidence: str = ""


class Conditions(BaseModel):
    question: Criterion
    evidence_basis: EvidenceBasis
    numeric_result: Criterion


class Verdict(BaseModel):
    scope: ScopeVerdict
    conditions: Conditions
    follow_up_action: FollowUpAction = Field(default_factory=FollowUpAction)
    question_types: list[str] = Field(default_factory=list)
    question_sentence: str = ""
    confidence: float = 0.0


def load_types(root: Path | None = None) -> tuple[str, set[str]]:
    cfg = yaml.safe_load(((root or ROOT) / "config" / "question_types.yaml").read_text(encoding="utf-8"))
    lines, ids = [], set()
    for group in ("analyst", "data_scientist"):
        for t in cfg[group]:
            lines.append(f"- {t['id']} {t['name']}: {t['desc']}")
            ids.add(t["id"])
    return "\n".join(lines), ids


def squash(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"\s+", " ", s).strip().lower()
    # HTML 요소 경계에서 구두점 앞에 생긴 공백은 인용 문구의 차이가 아니다.
    # 구두점·숫자·단어 자체는 제거하거나 바꾸지 않는다.
    return re.sub(r"\s+([,.;:!?])", r"\1", s)


def evidence_in_text(evidence: str, text: str) -> bool:
    e = squash(evidence)
    if not e:
        return False
    if e in squash(text):
        return True
    # PDF의 줄 끝 하이픈은 단어 분리 또는 복합어의 실제 하이픈일 수 있다.
    # 실제 한 줄 경계만 표시하고, 그 위치에서만 하이픈의 유지/생략을 허용한다.
    # 문단 경계, 단어 사이 공백, 인라인 하이픈과 숫자는 그대로 비교한다.
    marker = "\ue000"
    if marker in text or marker in evidence:
        return False
    marked = re.sub(r"(?<=[A-Za-z])-[ \t]*\r?\n[ \t]*(?=[a-z])", marker, text)
    if marked == text:
        return False
    pattern = []
    for i, char in enumerate(e):
        left = e[i - 1] if i else ""
        right = e[i + 1] if i + 1 < len(e) else ""
        if char == "-" and left in "abcdefghijklmnopqrstuvwxyz" and right in "abcdefghijklmnopqrstuvwxyz" and left and right:
            pattern.append("(?:-|" + marker + ")")
        else:
            pattern.append(re.escape(char))
            if char in "abcdefghijklmnopqrstuvwxyz" and right and right in "abcdefghijklmnopqrstuvwxyz":
                pattern.append(marker + "?")
    return re.search("".join(pattern), squash(marked)) is not None


def contains_numeric_literal(evidence: str) -> bool:
    """숫자로 적은 수치를 확인한다. 수치가 분석 질문에 답하는지는 별도 판단이다."""
    return re.search(r"(?<![A-Za-z_\d])\d", evidence) is not None


def build_prompt(post: dict, types_block: str, prompt_path: Path | None = None, *, max_chars: int = MAX_CHARS,
                 visual_context: dict | None = None) -> str:
    from judge_input_policy import validate_limit
    validate_limit(max_chars)
    from visual_evidence import prompt_supplement
    return (prompt_path or PROMPT).read_text(encoding="utf-8").format(
        question_types=types_block, title=post["title"], source=post["source"], text=post["text"][:max_chars]
    ) + prompt_supplement(visual_context)


BASELINE_FIELDS = ("id", "scope", "question", "evidence_basis", "numeric_result", "question_types", "screening_status")


def baseline_values(row: dict) -> dict[str, str]:
    return {key: (row.get(key) or "").strip() for key in BASELINE_FIELDS}


def human_baseline_sha256(row: dict) -> str:
    """모델 비교에 사용한 사람 채점값을 식별한다."""
    values = baseline_values(row)
    payload = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def frozen_baseline_matches(row: dict, directory: Path) -> bool:
    post_id = (row.get("id") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{12}", post_id):
        return False
    try:
        saved = json.loads((directory / f"{post_id}.json").read_text(encoding="utf-8"))
        expected = human_baseline_sha256(row)
        return (saved.get("version") == 1 and saved.get("id") == post_id
                and saved.get("human_baseline_sha256") == expected
                and human_baseline_sha256(saved.get("human", {})) == expected)
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def freeze_human_baselines(rows: dict[str, dict], directory: Path, judgments: Path) -> None:
    """첫 모델 호출 전에 사람 채점값을 원문 없이 보존한다. 기존 기준은 덮어쓰지 않는다."""
    prior: set[str] = set()
    if judgments.exists():
        for path in judgments.glob("*.jsonl"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    record = json.loads(line)
                    if record.get("prompt_version") == PROMPT_VERSION and record.get("id") in rows:
                        prior.add(record["id"])

    def verify(path: Path, post_id: str, expected: str) -> None:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if (saved.get("version") != 1 or saved.get("id") != post_id
                or saved.get("human_baseline_sha256") != expected
                or human_baseline_sha256(saved.get("human", {})) != expected):
            raise ValueError(f"{post_id}: 보존된 사람 채점과 현재 값이 다릅니다")

    for post_id, row in rows.items():
        if not re.fullmatch(r"[0-9a-f]{12}", post_id) or baseline_values(row)["id"] != post_id:
            raise ValueError(f"유효하지 않은 수집 글 ID: {post_id}")
        path = directory / f"{post_id}.json"
        if path.exists():
            verify(path, post_id, human_baseline_sha256(row))
        elif post_id in prior:
            raise ValueError(f"{post_id}: 모델 판정 전에 보존된 사람 채점이 없습니다")

    directory.mkdir(parents=True, exist_ok=True)
    for post_id, row in rows.items():
        path = directory / f"{post_id}.json"
        if path.exists():
            continue
        data = {"version": 1, "id": post_id, "frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "human_baseline_sha256": human_baseline_sha256(row), "human": baseline_values(row)}
        try:
            with path.open("x", encoding="utf-8", newline="\n") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write("\n")
        except FileExistsError:
            verify(path, post_id, human_baseline_sha256(row))


def previously_screened_ids(ids: set[str], directory: Path) -> set[str]:
    """운영 심사 또는 출처 불명의 v4 판정이 있으면 맹검 평가에 사용하지 않는다."""
    found: set[str] = set()
    if directory.exists():
        for path in directory.glob("*.jsonl"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                if (record.get("prompt_version") == PROMPT_VERSION and record.get("id") in ids
                        and record.get("run_mode") != "evaluation"):
                    found.add(record["id"])
    return found


def changed_evaluation_baselines(baselines: dict[str, str], directory: Path) -> set[str]:
    """첫 평가 뒤 사람 채점이 바뀌면 다른 모델을 같은 표본으로 평가하지 않는다."""
    changed: set[str] = set()
    if directory.exists():
        for path in directory.glob("*.jsonl"):
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                post_id = record.get("id")
                if (record.get("prompt_version") == PROMPT_VERSION and record.get("run_mode") == "evaluation"
                        and post_id in baselines and record.get("human_baseline_sha256") != baselines[post_id]):
                    changed.add(post_id)
    return changed


def load_dotenv() -> None:
    """프로젝트 폴더의 .env 를 읽어 비어 있는 환경변수만 채운다(별도 패키지 없이)."""
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if v.strip() and not os.environ.get(k.strip()):
                os.environ[k.strip()] = v.strip().strip('"').strip("'")


def score(post: dict, v: Verdict, valid_ids: set[str], *, max_chars: int = MAX_CHARS,
          visual_context: dict | None = None) -> dict:
    from judge_input_policy import validate_limit
    validate_limit(max_chars)
    # 인용은 실제 모델에 보낸 본문에서만 확인한다.
    prompt_text = post["text"][:max_chars]
    from visual_evidence import evidence_transcripts
    transcripts = evidence_transcripts(visual_context)
    result_transcripts = evidence_transcripts(visual_context,results_only=True)
    def origin(evidence):
        if evidence and evidence_in_text(evidence,prompt_text):return 'body'
        if evidence and evidence_in_text(evidence,transcripts):return 'verified_image_transcription'
        return None
    conds = {}
    for name in CONDITIONS:
        c = getattr(v.conditions, name)
        evidence_origin = origin(c.evidence)
        found = evidence_origin is not None
        effective = c.status
        if c.status == "pass" and not found:
            effective = "uncertain"
        if name == "numeric_result" and (
            (c.status == "pass" and not contains_numeric_literal(c.evidence))
            or (evidence_origin == "verified_image_transcription"
                and not evidence_in_text(c.evidence, result_transcripts))
        ):
            effective = "uncertain"
        if name == "evidence_basis":
            if c.status == "pass" and c.kind in {"toy_example", "none"}:
                effective = "fail"
            elif c.status == "pass" and c.kind == "uncertain":
                effective = "uncertain"
            elif c.status == "fail" and c.kind in {"company_data", "external_data", "method_simulation"}:
                effective = "uncertain"
            elif c.kind == "uncertain":
                effective = "uncertain"
        conds[name] = {
            "status": effective,
            "declared_status": c.status,
            "evidence": c.evidence,
            "evidence_found": found if c.evidence else None,
            "rationale": c.rationale,
            "counted": effective == "pass",
        }
        if name == "evidence_basis":
            conds[name]["kind"] = c.kind
        if visual_context:
            conds[name]['evidence_origin'] = evidence_origin

    scope = v.scope.status
    scope_evidence = "" if scope == "uncertain" else v.scope.evidence
    scope_found = origin(scope_evidence) is not None
    if scope == "out_of_scope" and not scope_found:
        scope = "uncertain"
    elif scope_evidence and not scope_found:
        scope = "uncertain"

    action_evidence = v.follow_up_action.evidence if v.follow_up_action.present else ""
    action_found = origin(action_evidence) is not None
    types = list(dict.fromkeys(t for t in v.question_types if t in valid_ids))
    invalid_types = [t for t in v.question_types if t not in valid_ids]
    result_status = screening_status(scope, conds, types, invalid_types)
    # 원문이 잘린 경우 뒤쪽 내용이 판단을 바꿀 수 있으므로 사람 검토로 보낸다.
    if len(post["text"]) > max_chars:
        result_status = "needs_review"
    return {
        "scope": {"status": scope, "declared_status": v.scope.status, "evidence": scope_evidence,
                  "evidence_found": scope_found if scope_evidence else None, "rationale": v.scope.rationale},
        "conditions": conds,
        "pass_conditions": all(conds[n]["counted"] for n in CONDITIONS),
        "question_types": types,
        "invalid_type_ids": invalid_types,
        "type_matched": bool(types),
        "follow_up_action": {"present": v.follow_up_action.present,
                             "evidence": action_evidence,
                             "evidence_found": action_found if action_evidence else None},
        "question_sentence": v.question_sentence,
        "confidence": v.confidence,
        "screening_status": result_status,
        "include": result_status == "candidate",
    }


def screening_status(scope: str, conditions: dict, types: list[str], invalid_types: list[str]) -> str:
    """범위·조건·유형 판단을 분리한 세 단계 결과를 계산한다."""
    if scope == "out_of_scope":
        return "exclude"
    statuses = [conditions[n]["status"] for n in CONDITIONS]
    if scope == "uncertain" or "uncertain" in statuses or invalid_types:
        return "needs_review"
    if scope != "in_scope" or "fail" in statuses:
        return "exclude"
    if not types:
        return "needs_review"
    return "candidate"


def validate_human_baseline(
    requested_ids: set[str], valid_ids: set[str], sheet: Path = HUMAN_SHEET
) -> list[str]:
    """Require complete, internally consistent human labels before any v4 model call."""
    if not sheet.exists():
        return [f"사람 채점표가 없습니다: {sheet}"]

    with sheet.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    by_id: dict[str, dict] = {}
    duplicates: set[str] = set()
    for row in rows:
        post_id = (row.get("id") or "").strip()
        if not post_id:
            continue
        if post_id in by_id:
            duplicates.add(post_id)
        by_id[post_id] = row

    errors: list[str] = []
    for post_id in sorted(requested_ids):
        if post_id in duplicates:
            errors.append(f"{post_id}: 채점표에 ID가 중복되어 있습니다")
            continue
        row = by_id.get(post_id)
        if row is None:
            errors.append(f"{post_id}: v4 사람 채점표에 행이 없습니다")
            continue

        scope = (row.get("scope") or "").strip().lower()
        question = (row.get("question") or "").strip().upper()
        evidence = (row.get("evidence_basis") or "").strip().lower()
        numeric = (row.get("numeric_result") or "").strip().upper()
        status = (row.get("screening_status") or "").strip().lower()
        raw_types = (row.get("question_types") or "").replace(",", " ").split()
        types = {item.upper() for item in raw_types}
        # 범위 밖이라고 사람이 판단했다면 나머지 조건을 미평가로 남길 수 있다.
        # 공란은 '?'(불확실하다고 판단)와 다르며 범위 안에서는 허용하지 않는다.
        blank_allowed = {""} if scope == "out_of_scope" else set()
        questions = {"Y", "N", "?"} | blank_allowed
        evidence_values = {"company_data", "external_data", "method_simulation", "toy_example", "none", "uncertain"} | blank_allowed

        if scope not in {"in_scope", "out_of_scope", "uncertain"}:
            errors.append(f"{post_id}: scope 를 채우세요 (in_scope/out_of_scope/uncertain)")
        if question not in questions:
            errors.append(f"{post_id}: question 을 Y/N/? 로 채우세요")
        if evidence not in evidence_values:
            errors.append(f"{post_id}: evidence_basis 를 scoring_guide.md 기준으로 채우세요")
        if numeric not in questions:
            errors.append(f"{post_id}: numeric_result 를 Y/N/? 로 채우세요")
        if status not in {"candidate", "exclude", "needs_review"}:
            errors.append(f"{post_id}: screening_status 를 채우세요")
        invalid_types = sorted(types - valid_ids)
        if invalid_types:
            errors.append(f"{post_id}: 알 수 없는 question_types: {', '.join(invalid_types)}")

        if (scope not in {"in_scope", "out_of_scope", "uncertain"}
                or question not in questions
                or evidence not in evidence_values
                or numeric not in questions
                or status not in {"candidate", "exclude", "needs_review"}
                or invalid_types):
            continue

        if scope == "out_of_scope":
            expected = "exclude"
        elif scope == "uncertain" or "?" in {question, numeric} or evidence == "uncertain":
            expected = "needs_review"
        elif question == "N" or evidence in {"toy_example", "none"} or numeric == "N":
            expected = "exclude"
        elif not types:
            expected = "needs_review"
        else:
            expected = "candidate"
        if status != expected:
            errors.append(f"{post_id}: screening_status 는 기준에 따라 {expected} 이어야 합니다 (현재 {status})")

    return errors


TOP_LEVEL_KEYS = ("scope", "follow_up_action", "question_types", "question_sentence", "confidence")


def repair_verdict_json(text: str) -> str | None:
    """자주 보이는 형식 오류 하나만 보정한다: 최상위 키를 conditions 안에 넣고 닫는 괄호를 빠뜨린 경우.

    닫는 괄호를 최대 두 개 붙여 해석되면, conditions 안에 들어간 최상위 키를 밖으로 꺼낸다.
    그 밖의 오류는 보정하지 않고 None 을 돌려준다.
    """
    for extra in ("}", "}}"):
        try:
            obj = json.loads(text + extra)
        except json.JSONDecodeError:
            continue
        conds = obj.get("conditions")
        if isinstance(conds, dict):
            for k in TOP_LEVEL_KEYS:
                if k in conds and k not in obj:
                    obj[k] = conds.pop(k)
        return json.dumps(obj, ensure_ascii=False)
    return None


def judge_one(cfg: dict, post: dict, types_block: str, valid_ids: set[str], call=llm.complete,
              prompt_path: Path | None = None, *, max_chars: int = MAX_CHARS,
              visual_context: dict | None = None) -> dict:
    """글 하나를 판정한 기록을 돌려준다. 호출·해석 오류도 기록으로 남긴다."""
    started = time.perf_counter()
    from judge_input_policy import validate_limit
    validate_limit(max_chars)
    if visual_context is None and re.fullmatch(r'[0-9a-f]{12}',str(post.get('id',''))):
        from visual_evidence import load_context
        context=load_context((prompt_path or PROMPT).resolve().parents[1],post)
        visual_context=context if context['state']!='none' else None
    if visual_context and visual_context.get('state')!='reviewed':
        raise ValueError('이미지 근거의 직접 확인이 필요합니다. 유료 호출하지 않았습니다.')
    rec = {"id": post["id"], "source": post["source"], "title": post["title"], "url": post["url"],
           "judge": cfg["name"], "provider": cfg["provider"], "model": cfg["model"],
           "source_chars": len(post["text"]), "prompt_chars": min(len(post["text"]), max_chars),
           "text_truncated": len(post["text"]) > max_chars,
           "prompt_version": PROMPT_VERSION,
           "judged_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if cfg["provider"] == "ollama_native":
        rec["context_tokens"] = cfg.get("num_ctx", 16384)
    if visual_context and visual_context.get('state')=='reviewed':
        from visual_evidence import evidence_transcripts
        rec['visual_context_sha256']=visual_context['sha256']
        rec['image_evidence_chars']=len(evidence_transcripts(visual_context))
    prompt = build_prompt(post, types_block, prompt_path,max_chars=max_chars,visual_context=visual_context)
    prompt_identity = json.dumps({"system": llm.JUDGE_SYSTEM, "user": prompt}, ensure_ascii=False,
                                 sort_keys=True, separators=(",", ":"))
    rec["prompt_sha256"] = hashlib.sha256(prompt_identity.encode("utf-8")).hexdigest()
    if cfg["provider"] == "codex_cli":
        rec["prompt_context"] = "Codex CLI adds its own instructions; prompt hash covers only the common system and user text"
    memory_monitor = PhysicalMemoryMonitor() if cfg["provider"] == "ollama_native" else None
    if memory_monitor:
        memory_monitor.start()
    raw = ""
    usage = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "attempts": 0}
    for attempt in range(cfg.get("max_attempts", 2)):  # 유료 비교는 필요시 재호출을 제한한다
        usage["attempts"] = attempt + 1
        try:
            raw = call(cfg, prompt)
            text = llm.extract_json(raw)
            try:
                v = Verdict.model_validate_json(text)
            except ValidationError:
                # extract_json 은 마지막 '}' 에서 자르므로 괄호가 빠진 응답의 뒤쪽 키를 잃는다.
                # 보정은 응답 원문의 첫 '{' 부터 끝까지를 대상으로 한다
                tail = re.sub(r"\s*```\s*$", "", raw[raw.find("{"):].strip()) if "{" in raw else text
                fixed = repair_verdict_json(tail) or repair_verdict_json(text)
                if fixed is None:
                    raise
                v = Verdict.model_validate_json(fixed)
                rec["json_repaired"] = True  # 형식만 보정했다. 판정 내용은 모델 응답 그대로다
            rec.update(score(post, v, valid_ids,max_chars=max_chars,visual_context=visual_context), error=None)
            rec.pop("raw", None)
            break
        except (ValidationError, json.JSONDecodeError) as e:
            rec.update(error=f"{type(e).__name__}: {str(e)[:300]}", raw=raw[:2000])
        except llm.LLMError as e:
            rec.update(error=f"LLMError: {str(e)[:300]}", raw=raw[:2000])
            if "JSON" not in str(e):
                break
        except Exception as e:  # 네트워크·SDK 오류는 기록하고 다음 글로 넘어간다
            rec.update(error=f"call: {type(e).__name__}: {str(e)[:300]}")
            break
        finally:
            for k in ("input_tokens", "output_tokens"):
                usage[k] += llm.LAST_USAGE.get(k) or 0
            attempt_cost = llm.LAST_USAGE.get("cost_usd")
            if attempt_cost is None:
                usage["cost_usd"] = None
            elif usage["cost_usd"] is not None:
                usage["cost_usd"] += attempt_cost
    rec["usage"] = usage
    rec["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    if memory_monitor:
        rec["memory"] = memory_monitor.finish()
    return rec


def run(cfg: dict, posts: list[dict], limit: int | None, mode: str = "evaluation",
        baselines: dict[str, str] | None = None) -> None:
    types_block, valid_ids = load_types()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{cfg['name']}.jsonl"
    # 현재 기준 판으로 오류 없이 판정을 마친 글만 완료로 친다.
    # 오류가 난 글과 옛 기준 판으로 판정한 글은 다시 판정한다
    latest: dict[str, dict] = {}
    if out.exists():
        for line in out.open(encoding="utf-8"):
            r = json.loads(line)
            if r.get("prompt_version") == PROMPT_VERSION:
                latest[r["id"]] = r
    done = {post_id for post_id, record in latest.items() if not record.get("error")
            and record.get("screening_status") in {"candidate", "exclude", "needs_review"}}
    todo = [p for p in posts if p["id"] not in done][:limit]
    print(f"[{cfg['name']}] {cfg['provider']} / {cfg['model']}: 판정 대상 {len(todo)}편 (이미 판정 {len(done)}편)")
    errors_in_row = 0
    for p in todo:
        rec = judge_one(cfg, p, types_block, valid_ids)
        rec["run_mode"] = mode
        if mode == "evaluation":
            rec["human_baseline_sha256"] = (baselines or {})[p["id"]]
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if rec.get("error"):
            status = "오류"
            errors_in_row += 1
        else:
            status = {"candidate": "후보", "exclude": "제외", "needs_review": "검토필요"}[rec["screening_status"]]
            errors_in_row = 0
        print(f"  {status:6} {p['source']:8} {p['title'][:60]}")
        if rec.get("error"):
            print(f"         {rec['error'][:160]}")
        if errors_in_row >= 3:
            print("  오류가 3번 연속 났다. 인증이나 설정을 확인한 뒤 다시 실행하면 오류 난 글부터 다시 판정한다.")
            break
        time.sleep(0.5)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", help="심사 설정에 등록한 이름. 생략하면 active 전체")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--show-prompt", action="store_true")
    ap.add_argument("--screen", action="store_true", help="선정된 active 모델로 새 글을 운영 심사한다")
    id_group = ap.add_mutually_exclusive_group()
    id_group.add_argument("--ids", nargs="+", help="새로 수집한 글 ID만 지정한다")
    id_group.add_argument("--ids-file", help="새 글 ID를 한 줄에 하나씩 적은 파일")
    a = ap.parse_args()
    if a.screen and is_public_release(ROOT):
        sys.exit('공개판 합의 심사는 tools/run_pipeline.py를 사용하세요.')
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv()

    judges, active = load_judges()
    from source_revisions import load_posts
    posts = list(load_posts(ROOT).values())
    if a.show_prompt:
        print(build_prompt(posts[0], load_types()[0]))
        return
    if not a.ids and not a.ids_file:
        sys.exit("새 글 ID를 --ids 또는 --ids-file로 지정하세요.")
    requested_ids = set(a.ids or [])
    if a.ids_file:
        requested_ids = {line.strip() for line in Path(a.ids_file).read_text(encoding="utf-8").splitlines()
                         if line.strip() and not line.lstrip().startswith("#")}
    if not requested_ids:
        sys.exit("지정된 새 글 ID가 없습니다.")

    legacy_sheet = ROOT / "data" / "review" / "manual_scoring.csv"
    baseline_ids = set()
    if legacy_sheet.exists():
        with legacy_sheet.open(encoding="utf-8-sig", newline="") as f:
            baseline_ids = {row["id"] for row in csv.DictReader(f) if row.get("id")}
    reused = sorted(requested_ids & baseline_ids)
    if reused:
        sys.exit(f"기존 평가 표본 ID는 judge_v4 에 사용할 수 없습니다: {', '.join(reused)}")
    posts_by_id = {p["id"]: p for p in posts}
    missing = sorted(requested_ids - posts_by_id.keys())
    if missing:
        sys.exit(f"원문 수집 목록에 없는 ID: {', '.join(missing)}")
    posts = [p for p in posts if p["id"] in requested_ids]

    baselines: dict[str, str] = {}
    baseline_rows: dict[str, dict] = {}
    if a.screen:
        if a.judge:
            sys.exit("운영 심사는 --judge 를 받지 않습니다. 비교 후 선정한 active 모델만 사용합니다.")
        if not active or len(active) > 2 or len(set(active)) != len(active):
            sys.exit("운영 심사에는 선정된 active 모델 1개 또는 서로 다른 2개가 필요합니다.")
    else:
        screened = sorted(previously_screened_ids(requested_ids, OUT_DIR))
        if screened:
            sys.exit("운영 심사 또는 출처 불명 판정이 있는 글은 맹검 평가에 사용할 수 없습니다: " + ", ".join(screened))
        baseline_errors = validate_human_baseline(requested_ids, load_types()[1], HUMAN_SHEET)
        if baseline_errors:
            sys.exit("모델을 부르기 전에 새 글 사람 채점을 완료해야 합니다.\n- " + "\n- ".join(baseline_errors))
        with HUMAN_SHEET.open(encoding="utf-8-sig", newline="") as f:
            baseline_rows = {row["id"]: row for row in csv.DictReader(f) if row.get("id") in requested_ids}
        baselines = {post_id: human_baseline_sha256(row) for post_id, row in baseline_rows.items()}
        changed = sorted(changed_evaluation_baselines(baselines, OUT_DIR))
        if changed:
            sys.exit("이전 평가 뒤 사람 채점이 바뀌어 같은 기준으로 비교할 수 없습니다: " + ", ".join(changed))

    names = active if a.screen else ([a.judge] if a.judge else active)
    if not names:
        sys.exit("활성 심사 모델이 없습니다. --judge 로 시험 모델 하나를 지정하세요.")
    for n in names:
        if n not in judges:
            sys.exit(f"심사 설정에 없는 이름: {n}")
    if not a.screen:
        try:
            freeze_human_baselines(baseline_rows, FROZEN_BASELINES, OUT_DIR)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            sys.exit(f"사람 채점 보존 실패: {exc}")
    for n in names:
        run(judges[n], posts, a.limit, "screen" if a.screen else "evaluation", baselines)


if __name__ == "__main__":
    main()
