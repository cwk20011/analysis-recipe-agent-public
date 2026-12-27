"""Encode the package's original demo catalog with an already-installed CPU model."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from desktop_search import validate_catalog
from desktop_trial_search import MODEL, TOKEN_LIMIT, model_identity, offline_network, split_text, token_counter
from retrieval_experiment import KINDS, chunks_for_record, freeze_digest


def build_demo_index(catalog, model_cache):
    validate_catalog(catalog, public_demo=True)
    with offline_network():
        from fastembed import TextEmbedding
        directory, identity = model_identity(model_cache)
        count = token_counter(directory)
        chunks = []
        for kind in KINDS:
            for row in catalog[kind]:
                for chunk in chunks_for_record(dict(row, kind=kind)):
                    chunks.extend(dict(chunk, text=piece) for piece in split_text(chunk['text'], count))
        model = TextEmbedding(model_name=MODEL, cache_dir=str(model_cache), local_files_only=True,
                              threads=2, providers=['CPUExecutionProvider'])
        model.model.tokenizer.enable_truncation(max_length=TOKEN_LIMIT)
        vectors = [vector.tolist() for vector in model.embed([chunk['text'] for chunk in chunks], batch_size=8)]
        if not chunks or len(vectors) != len(chunks) or any(len(v) != identity['dimensions'] for v in vectors):
            raise ValueError('합성 예제 문서와 CPU 벡터가 일치하지 않습니다.')
    return {'format_version': 1, 'catalog_sha256': freeze_digest(catalog), 'metadata': identity,
            'chunks': chunks, 'document_vectors': vectors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-cache', type=Path, default=ROOT / '.cache/search-model')
    parser.add_argument('--output', type=Path, default=ROOT / 'data/hybrid-public-index.json')
    args = parser.parse_args()
    catalog = json.loads((ROOT / 'fixtures/public_demo/catalog.json').read_text(encoding='utf-8'))
    index = build_demo_index(catalog, args.model_cache.resolve())
    content = json.dumps(index, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n'
    with args.output.open('x', encoding='utf-8') as stream:
        stream.write(content)
    print(json.dumps({'chunks': len(index['chunks']), 'output': str(args.output), 'network': False}))


if __name__ == '__main__':
    main()
