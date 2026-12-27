"""명시적으로 검토한 코드만 빈 라이브러리와 함께 검토용 ZIP으로 묶는다."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def is_private_input(path: PurePosixPath) -> bool:
    path = PurePosixPath(path.as_posix().casefold())
    private_trees = (
        'data/raw', 'data/judgments', 'data/state', 'data/analysis_cases', 'data/review',
        'data/recipes', 'data/references', 'data/library',
    )
    private_settings = {'config/judges.yaml', 'config/public_judges.yaml', 'config/sources.yaml'}
    private_directories = {'.git', '.cache', '.venv', '.ollama', '.codex', '.hermes', '.claude'}
    private_suffixes = {'.pem', '.key', '.sqlite', '.sqlite3', '.db', '.log', '.zip', '.gguf'}
    return (
        path.as_posix() in private_settings
        or any(path.is_relative_to(folder) for folder in private_trees)
        or not private_directories.isdisjoint(path.parts)
        or path.name == '.env'
        or path.name.startswith('.env.')
        or path.name in {'auth.json', 'credentials.json'}
        or path.name.endswith('.local.json')
        or path.suffix in private_suffixes
    )


def source_bytes(name: str, *, public: bool = False) -> bytes:
    relative = PurePosixPath(name)
    if (not name or '\\' in name or relative.is_absolute() or PureWindowsPath(name).drive
            or '..' in relative.parts or relative.as_posix() != name):
        raise ValueError(f'허용되지 않은 배포 경로: {name}')
    if public and is_private_input(relative):
        raise ValueError(f'공개판 복사 대상에 로컬 또는 운영 파일이 있습니다: {name}')
    resolved = (ROOT / name).resolve(strict=True)
    if not resolved.is_relative_to(ROOT.resolve()):
        raise ValueError(f'프로젝트 밖의 파일은 배포하지 않습니다: {name}')
    if public and is_private_input(PurePosixPath(resolved.relative_to(ROOT.resolve()).as_posix())):
        raise ValueError(f'공개판 복사 경로가 로컬 또는 운영 파일을 가리킵니다: {name}')
    return resolved.read_bytes()


def read_allowlist(path, *, public=False):
    files = {}
    seen = set()
    for line in source_bytes(path).decode('utf-8').splitlines():
        name = line.strip()
        if not name or name.startswith('#'):
            continue
        if name.casefold() in seen:
            raise ValueError(f'배포 경로 중복: {name}')
        files[name] = source_bytes(name, public=public)
        seen.add(name.casefold())
    return files


def verify_demo_index(index, catalog):
    from desktop_trial_search import MODEL, MODEL_FILES, TOKEN_LIMIT
    from retrieval_experiment import KINDS, chunks_for_record, freeze_digest

    if (not isinstance(index, dict) or set(index) != {'format_version', 'catalog_sha256', 'metadata', 'chunks', 'document_vectors'}
            or index['format_version'] != 1 or index['catalog_sha256'] != freeze_digest(catalog)):
        raise ValueError('하이브리드 색인은 동봉된 합성 예제만 포함해야 합니다.')
    metadata = index['metadata']
    identity = {'model': MODEL, 'model_token_limit': TOKEN_LIMIT, 'dimensions': 384, 'provider': 'CPUExecutionProvider'}
    if not isinstance(metadata, dict) or set(metadata) != identity.keys() | {'model_files_sha256'} or any(
            metadata[key] != value for key, value in identity.items()):
        raise ValueError('합성 예제 색인의 모델 정보가 다릅니다.')
    hashes = metadata['model_files_sha256']
    if not isinstance(hashes, dict) or set(hashes) != set(MODEL_FILES) or any(
            not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest) for digest in hashes.values()):
        raise ValueError('합성 예제 색인의 모델 파일 검증 기록이 다릅니다.')
    chunks, vectors = index['chunks'], index['document_vectors']
    if (not isinstance(chunks, list) or not isinstance(vectors, list) or not chunks or len(chunks) != len(vectors)
            or any(not isinstance(vector, list) or len(vector) != identity['dimensions'] or any(
                type(value) not in (float, int) or not math.isfinite(value) for value in vector) for vector in vectors)):
        raise ValueError('합성 예제 색인의 벡터 형식이 다릅니다.')
    offset = 0
    for kind in KINDS:
        for row in catalog[kind]:
            for expected in chunks_for_record(dict(row, kind=kind)):
                text = expected['text']
                while text:
                    chunk = chunks[offset] if offset < len(chunks) else {}
                    piece = chunk.get('text') if isinstance(chunk, dict) else None
                    if (not isinstance(piece, str) or not piece or not text.startswith(piece)
                            or chunk != dict(expected, text=piece)):
                        raise ValueError('색인 문장이 동봉된 합성 예제의 원문과 다릅니다.')
                    offset += 1
                    text = text[len(piece):]
    if offset != len(chunks):
        raise ValueError('색인에 추가 자료가 포함되어 있습니다.')


def export(output: Path, *, candidate=False, hybrid_index=None) -> dict:
    output = Path(output)
    if output.exists():
        raise FileExistsError('기존 출력 파일을 덮어쓰지 않습니다. 새 경로를 지정하세요.')
    if hybrid_index is not None and not candidate:
        raise ValueError('합성 예제 색인은 공개 후보에만 추가할 수 있습니다.')
    files = read_allowlist('config/public_release_files.txt' if candidate else 'config/release_files.txt',
                           public=candidate)
    guide = 'README.md' if candidate else 'docs/release_quickstart.md'
    instructions = 'AGENTS.md' if candidate else 'docs/release_agent_instructions.md'
    generated = {
        'README.md': source_bytes(guide),
        'AGENTS.md': source_bytes(instructions),
        '.gitignore': b'.venv/\n.cache/\n.env\n__pycache__/\ndata/raw/\ndata/judgments/\ndata/state/\n',
        'data/recipes/recipes.jsonl': b'',
        'data/references/references.jsonl': b'',
        'data/library/included.jsonl': b'',
        'data/review/consensus_approvals.jsonl': b'',
        'data/review/manual_scoring.csv': b'id,url,include\n',
        'data/review/manual_scoring_v4.csv': b'id,url,scope,question,evidence_basis,numeric_result,screening_status,question_types\n',
        'data/review/recipe_approvals.csv': b'id,decision,reviewer,reviewed_at,recipe_sha256\n',
    }
    catalog = None
    review_catalog = None
    if candidate:
        generated = {name: content for name, content in generated.items() if not name.startswith('data/')}
        sys.path.insert(0, str(ROOT / 'src'))
        from desktop_search import PUBLIC_DEMO_KIND, REVIEW_CATALOG_PATH, validate_catalog
        from retrieval_experiment import KINDS
        from settings import PUBLIC_JUDGES_FILE, PUBLIC_RELEASE_KIND
        generated['.gitignore'] += (b'/.venv*/\n/dist/\n/.DS_Store\n.env.*\n!.env.example\n'
                                    b'*.pem\n*.key\n*.sqlite*\n*.db\n*.log\n*.zip\n'
                                    b'*.local.json\n/data/analysis_cases/\n'
                                    b'/config/judges.yaml\n/config/public_judges.yaml\n/config/sources.yaml\n'
                                    b'/.ollama/\n/.codex/\n/.hermes/\n/.claude/\n'
                                    b'/data/recipes/\n/data/references/\n/data/review/\n/data/library/\n'
                                    b'/draft.json\n/review.json\n')
        generated['.env.example'] = (b'# Copy to .env only if your selected providers require keys.\n'
                                     b'RECIPE_JUDGE_A_KEY=\nRECIPE_JUDGE_B_KEY=\nANTHROPIC_API_KEY=\n')
        generated['config/full_text_inputs.json'] = b'{"schema_version": 1, "sources": []}\n'
        generated['data/catalog.json'] = files['fixtures/public_demo/catalog.json']
        catalog = json.loads(generated['data/catalog.json'])
        validate_catalog(catalog, public_demo=True)
        if REVIEW_CATALOG_PATH in files:
            review_catalog = json.loads(files[REVIEW_CATALOG_PATH])
            validate_catalog(review_catalog, public_review=True)
        if hybrid_index is not None:
            index = json.loads(Path(hybrid_index).read_text(encoding='utf-8'))
            verify_demo_index(index, catalog)
            generated['data/hybrid-public-index.json'] = (json.dumps(index, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
    reserved = {name.casefold() for name in generated} | {'release-manifest.json', 'bundle-manifest.json'}
    if reserved & {name.casefold() for name in files}:
        raise ValueError('배포 생성 파일은 복사 목록에 넣을 수 없습니다.')
    files.update(generated)
    if catalog is not None:
        hashes = {name: hashlib.sha256(value).hexdigest() for name, value in sorted(files.items())
                  if name not in generated or name in ('data/catalog.json', 'data/hybrid-public-index.json')}
        bundle = {'format_version': 1, 'bundle_kind': PUBLIC_DEMO_KIND,
                  'created_at': datetime.now(timezone.utc).isoformat(),
                  'counts': {kind: len(catalog[kind]) for kind in KINDS}, 'files': hashes}
        if review_catalog is not None:
            bundle['review_counts'] = {kind: len(review_catalog[kind]) for kind in KINDS}
        files['bundle-manifest.json'] = (json.dumps(bundle, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    manifest = {
        'format_version': 1,
        'bundle_kind': PUBLIC_RELEASE_KIND if candidate else 'code_preview_empty_library',
        'publication_ready': False,
        'license': 'MIT',
        'pending_decisions': ['third_party_material_distribution'],
        'files': {name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())},
    }
    if catalog is not None:
        manifest.update(demo_library_counts=bundle['counts'], demo_contents='original_synthetic_only',
                        hybrid_index_included=hybrid_index is not None,
                        pending_decisions=['repository_visibility_approval'],
                        local_config_files=[PUBLIC_JUDGES_FILE, 'config/sources.yaml'])
    if review_catalog is not None:
        manifest['review_catalog'] = {
            'path': REVIEW_CATALOG_PATH,
            'counts': bundle['review_counts'],
            'license': {
                'spdx_id': 'CC-BY-4.0',
                'scope': 'project_authored_catalog_content',
                'notice': 'LICENSE-CATALOG.md',
            },
        }
    files['release-manifest.json'] = (json.dumps(manifest, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in sorted(files.items()):
            archive.writestr(name, content)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as stream:
        stream.write(buffer.getvalue())
    return {'output': str(output), 'file_count': len(files), 'bytes': output.stat().st_size,
            'publication_ready': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--candidate', action='store_true', help='합성 예제와 검증된 공개 후보 코드를 내보냅니다.')
    parser.add_argument('--hybrid-index', type=Path, help='선택적으로 합성 예제의 CPU 색인을 포함합니다.')
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / 'src'))
    from settings import is_public_release

    try:
        candidate = args.candidate or is_public_release(ROOT)
        archive = 'analysis-recipe-agent-candidate.zip' if candidate else 'analysis-recipe-agent-code-preview.zip'
        output = args.output or ROOT / 'dist' / archive
        print(json.dumps(export(output, candidate=candidate, hybrid_index=args.hybrid_index), ensure_ascii=True))
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
