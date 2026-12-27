"""언어 모델 호출 계층. 선별기는 이 파일의 complete() 만 부른다.

config/judges.yaml 의 provider 값으로 호출 방식을 고른다. 모델을 바꿀 때는 설정만 고친다.

    claude_cli     로컬에 로그인된 Claude Code CLI(`claude -p`)로 부른다. API 키가 필요 없다.
    anthropic      공식 Anthropic SDK 로 부른다. ANTHROPIC_API_KEY 등 SDK 기본 인증을 쓴다.
    openai_compat  OpenAI 호환 API 로 부른다.
    ollama_native  로컬 Ollama의 /api/chat을 사용해 입력 자동 잘림을 막는다.

모든 제공자는 모델이 돌려준 텍스트를 그대로 돌려준다. JSON 추출은 extract_json() 이 맡는다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

JUDGE_SYSTEM = "You are a careful reviewer. Reply with a single JSON object only, no prose, no code fences."

# 데스크톱 앱 같은 상위 Claude 세션에서 실행될 때 물려받으면 하위 CLI 의 인증 방식이 바뀌는 변수
_CLI_ENV_DROP = ("CLAUDECODE", "CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_ENTRYPOINT")


class LLMError(RuntimeError):
    pass


# 마지막 호출의 사용량. 관찰 단계의 "호출 수와 비용" 기록에 쓴다
LAST_USAGE: dict = {}


def extract_json(text: str) -> str:
    """응답에서 JSON 객체 부분만 꺼낸다. 코드 펜스나 앞뒤 문장이 붙어 와도 처리한다."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        return m.group(1)
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(f"응답에 JSON 객체가 없다: {t[:200]}")
    return t[start : end + 1]


def _claude_cli(cfg: dict, prompt: str) -> str:
    exe = shutil.which(cfg.get("cli", "claude"))
    if not exe:
        raise LLMError("claude CLI 를 찾지 못했다. Claude Code 를 설치하고 로그인한다.")
    cmd = [
        exe, "-p",
        "--model", cfg["model"],
        "--output-format", "json",
        "--tools", "",                     # 도구를 쓰지 않는 단일 응답
        "--setting-sources", "project",    # 사용자 훅·플러그인이 응답을 바꾸지 않게 한다
        "--strict-mcp-config",
        "--no-session-persistence",
        "--system-prompt", JUDGE_SYSTEM,
    ]
    if cfg.get("effort"):
        cmd += ["--effort", cfg["effort"]]
    env = {k: v for k, v in os.environ.items() if k not in _CLI_ENV_DROP}
    proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                          env=env, timeout=cfg.get("timeout", 600))
    result = None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("type") == "result":
                result = obj
    if result is None:
        raise LLMError(f"claude CLI 결과를 읽지 못했다(exit {proc.returncode}): {(proc.stderr or proc.stdout)[:300]}")
    u = result.get("usage") or {}
    LAST_USAGE.update(
        input_tokens=(u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
        + (u.get("cache_read_input_tokens") or 0),
        output_tokens=u.get("output_tokens") or 0,
        cost_usd=result.get("total_cost_usd"),  # CLI 가 API 요금으로 환산한 값. 구독 사용 시 실제 청구액은 아니다
    )
    if result.get("is_error"):
        raise LLMError(f"claude CLI 오류: {str(result.get('result'))[:300]}")
    return str(result.get("result", ""))


def _anthropic(cfg: dict, prompt: str) -> str:
    import anthropic

    client = anthropic.Anthropic(max_retries=0)  # ANTHROPIC_API_KEY 또는 ant auth login 프로필
    kwargs = dict(
        model=cfg["model"],
        max_tokens=cfg.get("max_tokens", 16000),
        system=JUDGE_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": cfg.get("effort", "low")},
    )
    if cfg.get("fallbacks", True):
        # 안전 분류기가 거절하면 같은 요청을 서버가 대체 모델로 다시 실행한다
        resp = client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
    else:
        resp = client.messages.create(**kwargs)
    LAST_USAGE.update(input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens, cost_usd=None)
    if resp.stop_reason == "refusal":
        cat = getattr(resp.stop_details, "category", None) if resp.stop_details else None
        raise LLMError(f"모델이 거절했다(category={cat})")
    if resp.stop_reason == "max_tokens":
        raise LLMError("max_tokens 에 걸려 응답이 잘렸다")
    return "".join(b.text for b in resp.content if b.type == "text")


def _codex_cli(cfg: dict, prompt: str) -> str:
    """Codex 구독 경로로 비교한다. API와 달리 CLI의 추가 지침이 적용된다."""
    exe = shutil.which(cfg.get("cli", "codex"))
    if not exe:
        raise LLMError("codex CLI 를 찾지 못했습니다")
    # 프로젝트 지침과 파일이 평가에 개입하지 않게 빈 임시 작업 폴더를 사용한다.
    work_root = Path(__file__).resolve().parents[1] / "data" / "judgments"
    work_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="codex-eval-", dir=work_root) as tmp:
        cmd = [exe, "exec", "--model", cfg["model"], "--ephemeral", "--ignore-user-config",
               "--skip-git-repo-check", "--sandbox", "read-only", "--json", "--cd", tmp,
               "-c", 'model_reasoning_effort="low"', "-"]
        request = JUDGE_SYSTEM + "\nDo not use any tools or external sources.\n\n" + prompt
        proc = subprocess.run(cmd, input=request, capture_output=True, text=True, encoding="utf-8",
                              timeout=cfg.get("timeout", 600))
    events = []
    for line in proc.stdout.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    messages = [e["item"].get("text", "") for e in events
                if e.get("type") == "item.completed" and e.get("item", {}).get("type") == "agent_message"]
    for e in events:
        if e.get("type") == "turn.completed":
            u = e.get("usage") or {}
            LAST_USAGE.update(input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
                              cost_usd=None)
    if proc.returncode or not messages:
        errors = [e.get("message", "") or (e.get("error") or {}).get("message", "") for e in events
                  if e.get("type") in {"error", "turn.failed"}]
        raise LLMError(f"Codex CLI 실패 (exit {proc.returncode}): {(' '.join(errors) or proc.stderr)[:300]}")
    return messages[-1]


def _openai_compat(cfg: dict, prompt: str) -> str:
    from openai import OpenAI

    env_name = cfg.get("api_key_env")
    key = os.environ.get(env_name) if env_name else "not-needed"
    if not key:
        raise LLMError(f"환경변수 {env_name} 가 비어 있다. .env.example 을 참고한다.")
    limit = cfg.get("max_tokens")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise LLMError("max_tokens 는 양의 정수여야 합니다")
    # SDK의 자동 재시도로 예상하지 못한 추가 호출이 발생하지 않도록 한다.
    client = OpenAI(base_url=cfg["base_url"], api_key=key, max_retries=0)
    kwargs = dict(
        model=cfg["model"],
        messages=[{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": prompt}],
        temperature=0,
        response_format={"type": "json_object"},
    )
    if limit is not None:
        kwargs["max_tokens"] = limit
    resp = client.chat.completions.create(**kwargs)
    if resp.usage:
        LAST_USAGE.update(input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, cost_usd=None)
    if not resp.choices:
        raise LLMError("응답에 선택지가 없습니다")
    if resp.choices[0].finish_reason == "length":
        raise LLMError("출력 또는 문맥 한도에 걸려 응답이 잘렸습니다")
    return resp.choices[0].message.content or ""


def _ollama_native(cfg: dict, prompt: str) -> str:
    """로컬 Ollama에서 입력을 임의로 자르지 않고 문맥 한도를 명시한다."""
    import requests

    base = cfg["base_url"].rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"} or parsed.path:
        raise LLMError("ollama_native 는 로컬 HTTP 서버만 허용합니다")
    ctx = cfg.get("num_ctx", 16384)
    if isinstance(ctx, bool) or not isinstance(ctx, int) or ctx < 4096:
        raise LLMError("num_ctx 는 4096 이상의 정수여야 합니다")
    limit = cfg.get("num_predict")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise LLMError("num_predict 는 양의 정수여야 합니다")
    options = {"num_ctx": ctx, "temperature": 0}
    if limit is not None:
        options["num_predict"] = limit
    body = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": prompt}],
        "format": "json", "stream": False, "truncate": False, "shift": False,
        "options": options, "keep_alive": 0,
    }
    try:
        response = requests.post(base + "/api/chat", json=body, timeout=(10, cfg.get("timeout", 600)))
        if not response.ok:
            raise LLMError(f"Ollama HTTP {response.status_code}: {response.text[:300]}")
        result = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise LLMError(f"Ollama 호출 오류: {exc}") from exc
    if not result.get("done") or result.get("done_reason") == "length":
        raise LLMError("Ollama 응답이 끝나지 않았거나 출력·문맥 한도에 걸렸습니다")
    LAST_USAGE.update(input_tokens=result.get("prompt_eval_count") or 0,
                      output_tokens=result.get("eval_count") or 0, cost_usd=None)
    return (result.get("message") or {}).get("content") or ""


PROVIDERS = {"claude_cli": _claude_cli, "codex_cli": _codex_cli, "anthropic": _anthropic,
             "openai_compat": _openai_compat, "ollama_native": _ollama_native}


def complete(cfg: dict, prompt: str) -> str:
    try:
        fn = PROVIDERS[cfg["provider"]]
    except KeyError:
        raise LLMError(f"알 수 없는 provider: {cfg.get('provider')} (가능: {', '.join(PROVIDERS)})")
    LAST_USAGE.clear()
    return fn(cfg, prompt)
