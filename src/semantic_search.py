"""CPU 임베딩을 사용하는 로컬 전용 검색. 모델 파일은 미리 설치돼 있어야 한다."""
from __future__ import annotations

import json
import math
import re
import threading
from pathlib import Path

from recipe_search import QUESTION_CODE_RE, load_question_types, load_records, RECIPES_PATH
from reference_search import REFERENCES_PATH

ROOT = Path(__file__).resolve().parents[1]
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CACHE = ROOT / ".cache" / "search-model"
MIN_SIMILARITY = 0.35  # 소규모 예비 질문에서 조정한 보수적 임계값; 완전한 관련성 보장은 아니다.
_lock = threading.RLock()
_model = None
_index_value = None
_index_stamp = None


def _embedder():
    global _model
    if _model is None:
        from fastembed import TextEmbedding
        _model = TextEmbedding(model_name=MODEL, cache_dir=str(CACHE), threads=2, local_files_only=True)
    return _model


def _unit(vector):
    values = [float(x) for x in vector]
    norm = math.sqrt(sum(x * x for x in values))
    return [x / norm for x in values] if norm else values


def _document(record):
    recipe = record.get("recipe", {})
    return " ".join([record.get("title", ""), record.get("case_summary", record.get("summary", "")),
                     *record.get("approach", []), recipe.get("when_to_use", "")])


def _index():
    global _index_stamp, _index_value
    stamp = tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in (RECIPES_PATH, REFERENCES_PATH))
    with _lock:
        if stamp == _index_stamp and _index_value is not None:
            return _index_value
        recipes = load_records()
        refs = [json.loads(line) for line in REFERENCES_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
        refs = [x for x in refs if x.get("review_status") == "사용자 승인" and x.get("category") == "방법론 참고자료"]
        records = [("recipes", x) for x in recipes] + [("references", x) for x in refs]
        vectors = list(_embedder().embed([_document(x) for _, x in records], batch_size=8))
        if len(vectors) != len(records):
            raise RuntimeError("검색 인덱스의 자료 수가 일치하지 않습니다")
        _index_value = [(kind, record, _unit(vector)) for (kind, record), vector in zip(records, vectors)]
        _index_stamp = stamp
        return _index_value


def _embed_query(question):
    if re.search(r"결제|체크아웃", question) and re.search(r"포기|이탈|중단|그만", question):
        question += " 결제 퍼널 전환"
    with _lock:
        return _unit(next(_embedder().embed([question])))


def _intent_types(question):
    if re.search(r"회원|고객|사용자|유저|이용자", question) and re.search(r"계속\s*이용|계속\s*사용|다시\s*이용|재방문", question):
        return {"A08"}
    if re.search(r"결제|체크아웃", question) and re.search(r"포기|이탈|중단|그만", question):
        return {"A05"}
    return set()


def search(question, question_types=None, limit=5):
    query = question.strip()
    if not query:
        raise ValueError("분석 질문을 입력해야 합니다")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5:
        raise ValueError("limit은 1부터 5 사이여야 합니다")
    codes = sorted({c.upper() for c in (question_types or QUESTION_CODE_RE.findall(query))})
    invalid = sorted(set(codes) - set(load_question_types()))
    if invalid:
        raise ValueError("알 수 없는 질문 유형 코드: " + ", ".join(invalid))
    inferred = _intent_types(query) if not codes else set()
    records = _index()
    qvec = _embed_query(query)
    ranked = {"recipes": [], "references": []}
    for kind, record, vector in records:
        if codes and not set(codes).intersection(record.get("question_types", [])):
            continue
        if inferred and not inferred.intersection(record.get("question_types", [])):
            continue
        score = sum(a * b for a, b in zip(qvec, vector))
        if score >= (0.20 if inferred else MIN_SIMILARITY):
            result = {k: v for k, v in record.items() if k != "keywords"}
            result["match_reasons"] = ["질문과 사례의 의미가 비슷한 후보입니다. 관련성을 확인하세요."]
            ranked[kind].append((score, record["id"], result))
    sources = {}
    for kind, rows in ranked.items():
        rows.sort(key=lambda row: (-row[0], row[1]))
        sources[kind] = {"status": "ok", "data": {"results": [row[2] for row in rows[:limit]]}}
    return {"question": query, "sources": sources, "search_mode": "local_semantic",
            "next_step": "review_relevance" if any(ranked.values()) else "consider_web_search",
            "notice": "로컬 의미 검색 결과입니다. 관련성을 확인하세요. 웹 검색은 실행하지 않았습니다."}
