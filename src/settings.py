"""설정 파일 읽기. 여러 스크립트가 같은 방식으로 심사 모델 목록을 읽게 한다."""
from __future__ import annotations

import json
from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_RELEASE_KIND = 'open_source_demo_candidate'
PUBLIC_JUDGES_FILE = 'config/public_judges.yaml'
PUBLIC_JUDGES_EXAMPLE = 'config/public_judges.example.yaml'


def is_public_release(root: Path) -> bool:
    manifest = root / 'release-manifest.json'
    return manifest.is_file() and json.loads(manifest.read_text(encoding='utf-8')).get('bundle_kind') == PUBLIC_RELEASE_KIND


def public_judges_path(root: Path) -> Path:
    local = root / PUBLIC_JUDGES_FILE
    return local if local.is_file() else root / PUBLIC_JUDGES_EXAMPLE


def load_judges(root: Path = ROOT) -> tuple[dict[str, dict], list[str]]:
    """(이름별 모델 설정, active 목록)을 돌려준다."""
    path = public_judges_path(root) if is_public_release(root) else root / 'config/judges.yaml'
    cfg = yaml.safe_load(path.read_text(encoding='utf-8'))
    judges = {j["name"]: j for j in cfg["judges"]}
    # An explicitly empty active list means no project judge is selected yet.
    # Fall back only when older config files omit the key entirely.
    active = cfg["active"] if "active" in cfg else list(judges)[:2]
    unknown = [a for a in active if a not in judges]
    if unknown:
        raise SystemExit(f"{path.name}의 active 목록에 정의되지 않은 이름이 있습니다: {unknown}")
    return judges, active


def load_public_consensus_judges(root: Path, providers: set[str], *, allow_unconfigured: bool = False) -> dict[str, dict]:
    """공개판 설정에서 두 모델과 단일 호출에 사용할 설정을 확인한다."""
    try:
        config = yaml.safe_load(public_judges_path(root).read_text(encoding='utf-8'))
    except yaml.YAMLError as error:
        raise ValueError(f'{PUBLIC_JUDGES_FILE}의 YAML 형식을 확인하세요.') from error
    if not isinstance(config, dict):
        raise ValueError(f'{PUBLIC_JUDGES_FILE}에 심사 모델 설정이 필요합니다.')
    names = config.get('active')
    definitions = config.get('judges')
    if not isinstance(definitions, list) or any(not isinstance(row, dict) for row in definitions):
        raise ValueError('공개판 judges에 심사 모델 설정 목록이 필요합니다.')
    if names == [] and allow_unconfigured:
        return {}
    if (not isinstance(names, list) or len(names) != 2
            or any(not isinstance(name, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', name) for name in names)
            or len(set(names)) != 2):
        raise ValueError(f'{PUBLIC_JUDGES_FILE}의 active에 서로 다른 심사 이름을 정확히 두 개 지정하세요.')

    selected = {}
    for name in names:
        matches = [row for row in definitions if row.get('name') == name]
        if len(matches) != 1:
            raise ValueError(f'{name}: 심사 모델 설정이 없거나 중복됐습니다.')
        row = dict(matches[0], max_attempts=1)
        provider, model = row.get('provider'), row.get('model')
        if not isinstance(provider, str) or provider not in providers:
            raise ValueError(f'{name}: 지원하는 심사 제공자를 지정하세요.')
        if not isinstance(model, str) or not model.strip() or model != model.strip():
            raise ValueError(f'{name}: 사용할 모델 ID를 지정하세요.')
        if provider in {'openai_compat', 'anthropic'}:
            limit = row.setdefault('max_tokens', 4096)
            if type(limit) is not int or not 1 <= limit <= 4096:
                raise ValueError(f'{name}: 출력 한도는 1~4096토큰이어야 합니다.')
        if provider in {'openai_compat', 'ollama_native'} and (
                not isinstance(row.get('base_url'), str) or not row['base_url'].strip()):
            raise ValueError(f'{name}: 모델 서버 주소를 지정하세요.')
        if provider == 'anthropic':
            row['fallbacks'] = False
        if provider == 'openai_compat' and 'api_key_env' in row and (
                not isinstance(row['api_key_env'], str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', row['api_key_env'])):
            raise ValueError(f'{name}: API 키를 읽을 환경변수 이름을 지정하세요.')
        selected[name] = row

    if len({row['model'].casefold() for row in selected.values()}) != 2:
        raise ValueError('공개판 합의에는 서로 다른 모델 ID 두 개가 필요합니다.')
    return selected
