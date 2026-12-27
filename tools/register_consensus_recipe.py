"""사용자가 허용한 두 모델 후보 합의 레시피를 출처와 함께 등록한다."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from recipe_approvals import CONSENSUS, PUBLIC_CONSENSUS_POLICY, _direct_decisions, recipe_sha256  # noqa: E402
from render_recipes import DATA_PATH, validate_recipe_record  # noqa: E402
from settings import is_public_release
import judge  # noqa: E402
import llm  # noqa: E402
from library_audit import read_records
from judge_input_policy import input_limit


def latest(path: Path, post_id: str) -> dict:
    found = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    matches = [r for r in found if r.get("id") == post_id and r.get("run_mode") == "screen"]
    if not matches:
        raise ValueError(f"{post_id}: 운영 심사 결과가 없습니다: {path.name}")
    return matches[-1]


def current_prompt_sha256(post_id: str, source_url: str, version: str, root: Path | None = None) -> str:
    """현재 수집 본문과 운영 기준에서 심사 입력 해시를 재계산한다."""
    if version != judge.PROMPT_VERSION:
        raise ValueError(f"{post_id}: 현재 운영 기준과 심사 입력 기준이 다릅니다")
    base = root or ROOT
    try:
        from source_revisions import load_posts
        posts = list(load_posts(base).values())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{post_id}: 현재 심사 입력 원문을 읽을 수 없습니다") from exc
    matches = [post for post in posts if post.get("id") == post_id]
    if len(matches) != 1 or matches[0].get("url", "").rstrip("/") != source_url.rstrip("/"):
        raise ValueError(f"{post_id}: 현재 심사 입력 원문 ID 또는 URL을 확인할 수 없습니다")
    types_block, _ = judge.load_types(base)
    from visual_evidence import load_context
    # 기존 비해시 ID의 텍스트 전용 호환 입력도 같은 프롬프트를 유지한다.
    context=(load_context(base,matches[0]) if re.fullmatch(r'[0-9a-f]{12}',post_id) or 'visuals' in matches[0]
             else {'state':'none'})
    if context['state'] not in {'none','reviewed'}:
        raise ValueError('이미지 근거를 먼저 확인해야 합니다.')
    prompt = judge.build_prompt(matches[0], types_block, base / judge.PROMPT_FILE,
                               max_chars=input_limit(base,matches[0]),
                               visual_context=context if context['state']=='reviewed' else None)
    identity = json.dumps({"system": llm.JUDGE_SYSTEM, "user": prompt}, ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def register(draft: Path, root: Path | None = None, *, expected_sha256: str | None = None,
             expected_judges: dict[str, dict] | None = None) -> None:
    base = root or ROOT
    data_path = base / 'data/recipes/recipes.jsonl' if root else DATA_PATH
    consensus = base / 'data/review/consensus_approvals.jsonl' if root else CONSENSUS
    recipe = json.loads(draft.read_text(encoding="utf-8-sig"))
    if expected_sha256 is not None and recipe_sha256(recipe)!=expected_sha256:
        raise ValueError('등록할 내용이 검토한 초안 해시와 다릅니다.')
    recipe["review_status"] = "model_consensus"
    validate_recipe_record(recipe)
    post_id = recipe["id"]
    human_decisions = base / 'data/review/recipe_approvals.csv'
    public_release = is_public_release(base)
    if public_release:
        if not expected_sha256 or expected_judges is None:
            raise ValueError('공개판은 원문 검토 기록과 두 모델을 검증하는 tools/run_reviewed_batch.py로 수록하세요.')
        from pipeline_repository import Repository
        repo = Repository(base)
        configs = repo.config()
        if configs != expected_judges:
            raise ValueError('원문 검토 뒤 심사 모델 설정이 바뀌었습니다.')
        post = repo.raw().get(post_id)
        if post is None:
            raise ValueError('현재 심사한 원문을 찾을 수 없습니다.')
        if _direct_decisions(human_decisions.with_name('direct_recipe_approvals.jsonl')).get(post_id, {}).get('decision') == 'reject':
            raise ValueError(f'{post_id}: 사람이 거절한 수록을 모델 합의로 덮어쓰지 않습니다')
    if human_decisions.exists():
        with human_decisions.open(encoding='utf-8-sig', newline='') as stream:
            if any(row.get('id') == post_id and (row.get('decision') or '').strip().lower() == 'reject'
                   for row in csv.DictReader(stream)):
                raise ValueError(f'{post_id}: 사람이 거절한 수록을 모델 합의로 덮어쓰지 않습니다')
    existing = read_records(data_path)
    if any(r.get("id") == post_id for r in existing):
        raise ValueError(f"이미 수록된 ID: {post_id}")
    previous = [json.loads(line) for line in consensus.read_text(encoding="utf-8").splitlines() if line.strip()] if consensus.exists() else []
    matches = [record for record in previous if record.get("id") == post_id]
    if len(matches) > 1:
        raise ValueError(f"합의 기록이 중복된 ID: {post_id}")
    votes = []
    inputs = []
    if public_release:
        names = sorted(configs)
    else:
        from operations_policy import OPERATIONS_JUDGES

        names = OPERATIONS_JUDGES
    for name in names:
        vote = latest(base / "data" / "judgments" / f"{name}.jsonl", post_id)
        if vote.get("judge") != name:
            raise ValueError(f"{post_id}: {name}의 심사 입력 기록에 다른 판정자가 표시되어 있습니다")
        if vote.get("error") or vote.get("screening_status") != "candidate" or vote.get("url", "").rstrip("/") != recipe["source_url"].rstrip("/"):
            raise ValueError(f"{post_id}: {name}의 일치하는 후보 판정이 없습니다")
        if public_release and repo.vote_state(post, configs[name], vote) != 'cached':
            raise ValueError(f'{post_id}: {name}의 심사 설정 또는 원문 근거를 다시 확인하세요.')
        digest = vote.get("prompt_sha256")
        version = vote.get("prompt_version")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or not isinstance(version, str) or not version.strip():
            raise ValueError(f"{post_id}: {name}의 심사 입력을 확인할 수 없습니다")
        inputs.append((version, digest))
        payload = json.dumps(vote, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        votes.append({"judge": name, "status": "candidate", "prompt_version": vote.get("prompt_version"),
                      "judgment_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest()})
        if public_release:
            votes[-1].update(provider=vote['provider'], model=vote['model'], judge_config_sha256=vote['judge_config_sha256'])
    if inputs[0] != inputs[1]:
        raise ValueError(f"{post_id}: 두 모델의 심사 입력 또는 기준이 다릅니다")
    if inputs[0][1] != current_prompt_sha256(post_id, recipe["source_url"], inputs[0][0], base):
        raise ValueError(f"{post_id}: 현재 원문 또는 기준이 심사 입력과 다릅니다")
    approval = {"id": post_id, "source_url": recipe["source_url"], "policy": "user_authorized_model_consensus",
                "recipe_sha256": recipe_sha256(recipe), "votes": votes}
    if public_release:
        approval.update(policy=PUBLIC_CONSENSUS_POLICY, prompt_sha256=inputs[0][1])
    # 이전에 합의만 저장됐다면 모든 내용이 일치하는 경우에만 재시도한다.
    if matches and matches[0] != approval:
        raise ValueError(f"{post_id}: 기존 합의 기록이 현재 레시피 또는 판정과 다릅니다")
    if not matches:
        consensus.parent.mkdir(parents=True, exist_ok=True)
        with consensus.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(approval, ensure_ascii=False) + "\n")
    data_path.parent.mkdir(parents=True, exist_ok=True)
    with data_path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(recipe, ensure_ascii=False) + "\n")
    print(f"{post_id}: 두 모델 합의로 수록 (사람 개별 승인 아님)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", type=Path)
    register(parser.parse_args().draft)
