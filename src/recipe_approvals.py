"""사람 승인 또는 사용자가 허용한 두 모델 합의 수록을 확인한다."""
from __future__ import annotations

import csv
import argparse
import hashlib
import json
import re
from datetime import date
from pathlib import Path

from settings import is_public_release

ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT / "data" / "review" / "manual_scoring.csv"
V4 = ROOT / "data" / "review" / "manual_scoring_v4.csv"
V5 = ROOT / "data" / "review" / "manual_scoring_v5_draft.csv"
APPROVALS = ROOT / "data" / "review" / "recipe_approvals.csv"
CONSENSUS = ROOT / "data" / "review" / "consensus_approvals.jsonl"
PUBLIC_CONSENSUS_POLICY = 'public_configured_model_consensus'


def recipe_sha256(record: dict) -> str:
    """내용을 결정적인 JSON으로 변환해 사람이 검토한 레시피 판을 식별한다."""
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _rows(path: Path, *, optional=False) -> list[dict[str, str]]:
    if optional and not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _direct_decisions(path: Path) -> dict[str, dict]:
    """전체 초안 승인을 기준별 사람 채점이나 모델 합의와 분리한다."""
    if not path.exists():
        return {}
    decisions = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        post_id = row.get('id', '')
        if not isinstance(post_id, str) or not re.fullmatch(r'[0-9a-f]{12}', post_id) or post_id in decisions:
            raise ValueError('직접 초안 승인 ID 누락 또는 중복')
        if (row.get('policy') != 'user_reviewed_recipe_draft'
                or row.get('decision') not in {'approve', 'reject'}
                or not isinstance(row.get('reviewer'), str) or not row['reviewer'].strip()):
            raise ValueError(f'{post_id}: 직접 초안 승인 근거가 유효하지 않습니다')
        if not isinstance(row.get('source_url'), str) or not row['source_url'].startswith('https://'):
            raise ValueError(f'{post_id}: 직접 초안 승인 원문 URL이 필요합니다')
        sha = row.get('recipe_sha256', '')
        if row['decision'] == 'approve' and (not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha)):
            raise ValueError(f'{post_id}: 직접 승인한 초안 해시가 필요합니다')
        try:
            date.fromisoformat(row.get('reviewed_at', ''))
        except (ValueError, TypeError) as exc:
            raise ValueError(f'{post_id}: 직접 초안 승인일은 YYYY-MM-DD 형식이어야 합니다') from exc
        decisions[post_id] = row
    return decisions


def ensure_approved(records: list[dict], legacy: Path = LEGACY, v4: Path = V4,
                    approvals: Path = APPROVALS, v5: Path = V5,
                    consensus: Path = CONSENSUS, *, public_release: bool | None = None) -> None:
    """사람 승인과 사용자가 허용한 두 모델 합의 수록을 구분해 확인한다."""
    public_release = is_public_release(ROOT) if public_release is None else public_release
    direct = _direct_decisions(approvals.with_name('direct_recipe_approvals.jsonl'))
    old = {row["id"]: row for row in _rows(legacy, optional=public_release) if row.get("id")}
    new = {row["id"]: row for row in _rows(v4, optional=public_release) if row.get("id")}
    required = ("scope", "question", "evidence_basis", "numeric_result", "screening_status")
    if v5.exists():
        for row in _rows(v5):
            post_id = row.get("id")
            if not post_id or not all((row.get(key) or "").strip() for key in required):
                continue
            previous = new.get(post_id)
            if previous and all((previous.get(key) or "").strip() for key in required):
                if (previous.get("url") or "").strip().rstrip("/") != (row.get("url") or "").strip().rstrip("/"):
                    raise ValueError(f"{post_id}: v4와 v5 사람 채점표의 원문 URL이 다릅니다")
            new[post_id] = row
    decisions: dict[str, dict[str, str]] = {}
    for row in _rows(approvals, optional=public_release):
        post_id = (row.get("id") or "").strip()
        if not any((value or "").strip() for value in row.values()):
            continue
        if not post_id or post_id in decisions:
            raise ValueError(f"레시피 승인 ID 누락 또는 중복: {post_id}")
        decision = (row.get("decision") or "").strip().lower()
        reviewer = (row.get("reviewer") or "").strip()
        reviewed_at = (row.get("reviewed_at") or "").strip()
        if decision not in {"approve", "reject"} or not reviewer:
            raise ValueError(f"{post_id}: 사람의 승인/거절과 검토자를 기록해야 합니다")
        digest = (row.get("recipe_sha256") or "").strip().lower()
        if decision == "approve" and not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"{post_id}: 검토한 레시피의 SHA-256을 기록해야 합니다")
        try:
            date.fromisoformat(reviewed_at)
        except ValueError as exc:
            raise ValueError(f"{post_id}: 검토일은 YYYY-MM-DD 형식이어야 합니다") from exc
        if post_id not in new:
            raise ValueError(f"{post_id}: 새 글 사람 채점표에서 ID를 찾을 수 없습니다")
        if any(not (new[post_id].get(key) or "").strip() for key in required):
            raise ValueError(f"{post_id}: 새 글 사람 채점이 완료되지 않았습니다")
        if new[post_id]["screening_status"].strip() not in {"candidate", "exclude", "needs_review"}:
            raise ValueError(f"{post_id}: 사람 채점 상태가 유효하지 않습니다")
        decisions[post_id] = row

    agreed = {}
    if consensus.exists():
        for line in consensus.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            post_id = item.get("id", "")
            votes = item.get("votes", [])
            policy = item.get('policy')
            if not post_id or post_id in agreed or not isinstance(votes, list) or len(votes) != 2 or any(
                    not isinstance(vote, dict) for vote in votes):
                raise ValueError(f"합의 수록 기록 오류: {post_id}")
            if policy == 'user_authorized_model_consensus' and not public_release:
                from operations_policy import OPERATIONS_JUDGES

                if {v.get('judge') for v in votes} != set(OPERATIONS_JUDGES):
                    raise ValueError(f'{post_id}: 두 운영 모델 판정이 필요합니다')
            elif policy == PUBLIC_CONSENSUS_POLICY and public_release:
                if (not all(isinstance(v.get(key), str) and v[key].strip()
                            for v in votes for key in ('judge', 'provider', 'model', 'prompt_version'))
                        or len({v['judge'] for v in votes}) != 2
                        or len({v['model'].strip().casefold() for v in votes}) != 2
                        or len({v['prompt_version'] for v in votes}) != 1
                        or not all(re.fullmatch(r'[0-9a-f]{64}', v.get('judge_config_sha256', '')) for v in votes)
                        or not re.fullmatch(r'[0-9a-f]{64}', item.get('prompt_sha256', ''))):
                    raise ValueError(f'{post_id}: 공개판 합의에 두 모델과 동일한 심사 입력 기록이 필요합니다')
            else:
                raise ValueError(f'합의 수록 기록 오류: {post_id}')
            if any(v.get("status") != "candidate" or not re.fullmatch(r"[0-9a-f]{64}", v.get("judgment_sha256", "")) for v in votes):
                raise ValueError(f"{post_id}: 후보 판정과 판정 해시가 필요합니다")
            if not re.fullmatch(r"[0-9a-f]{64}", item.get("recipe_sha256", "")):
                raise ValueError(f"{post_id}: 레시피 해시가 필요합니다")
            agreed[post_id] = item

    for record in records:
        post_id = record.get("id", "")
        if post_id in direct and direct[post_id]['decision'] == 'reject':
            raise ValueError(f'{post_id}: 사람이 거절한 초안입니다')
        if post_id in old and (old[post_id].get("include") or "").strip().upper() == "Y":
            source = old[post_id]
        elif post_id in decisions and decisions[post_id]["decision"].strip().lower() == "approve":
            source = new[post_id]
            if recipe_sha256(record) != decisions[post_id]["recipe_sha256"].strip().lower():
                raise ValueError(f"{post_id}: 레시피 내용이 승인된 판과 다릅니다. 다시 검토해야 합니다")
        elif post_id in direct and (post_id not in decisions or decisions[post_id]['decision'].strip().lower() != 'reject'):
            approval = direct[post_id]
            if recipe_sha256(record) != approval['recipe_sha256']:
                raise ValueError(f'{post_id}: 직접 승인한 초안의 내용과 다릅니다')
            source = {'url': approval['source_url']}
        elif post_id in agreed and (post_id not in decisions or decisions[post_id]["decision"].strip().lower() != "reject"):
            source = {"url": agreed[post_id].get("source_url", "")}
            if recipe_sha256(record) != agreed[post_id]["recipe_sha256"]:
                raise ValueError(f"{post_id}: 합의 수록 이후 레시피가 변경됐습니다")
        else:
            raise ValueError(f"{post_id}: 사람이 승인한 레시피가 아닙니다")
        if record.get("source_url", "").rstrip("/") != (source.get("url") or "").strip().rstrip("/"):
            raise ValueError(f"{post_id}: 레시피의 원문 URL이 사람 채점표와 다릅니다")


def main() -> None:
    parser = argparse.ArgumentParser(description="사람이 검토할 레시피 JSON의 내용 해시를 확인한다")
    parser.add_argument("--hash", required=True, type=Path, help="레시피 한 건을 담은 JSON 파일")
    args = parser.parse_args()
    try:
        record = json.loads(args.hash.read_text(encoding="utf-8-sig"))
        if not isinstance(record, dict) or not record.get("id"):
            raise ValueError("레시피 JSON 객체와 id가 필요합니다")
        print(f"id: {record['id']}\nrecipe_sha256: {recipe_sha256(record)}")
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(2, f"레시피 해시 계산 실패: {exc}\n")


if __name__ == "__main__":
    main()
