"""Opt-in company-local case store. No network, artifact reads or public exports."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import unicodedata
from uuid import uuid4
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

STATES = ('planned', 'executed_unverified', 'reviewed', 'needs_review', 'invalidated')
APP_ID = 0x41524353
SEARCH_INDEX_VERSION = 1
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Artifact(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    label: Text
    location: Text
    version: str = Field(default='', max_length=200)


class Check(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    check: Text
    result: Literal['not_run', 'passed', 'failed', 'inconclusive'] = 'not_run'
    evidence_ref: str = Field(default='', max_length=2000)
    reviewer: str = Field(default='', max_length=200)
    reviewed_at: str = Field(default='', max_length=80)
    note: str = Field(default='', max_length=2000)


class CaseInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    schema_version: Literal[1] = 1
    case_id: None = None
    recipe_links: list[dict] = Field(default_factory=list, max_length=0)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    visibility: Literal['company_internal'] = 'company_internal'
    automatic_public_export: Literal[False] = False
    status: Literal['planned', 'executed_unverified', 'reviewed', 'needs_review', 'invalidated'] = 'planned'
    conditions: list[Text] = Field(default_factory=list, max_length=30)
    adaptations: list[Text] = Field(default_factory=list, max_length=30)
    tags: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]] = Field(default_factory=list, max_length=20)
    analysis_artifacts: list[Artifact] = Field(default_factory=list, max_length=30)
    validation_checks: list[Check] = Field(default_factory=list, max_length=50)
    observed_results: list[Text] = Field(default_factory=list, max_length=30)
    limitations: list[Text] = Field(default_factory=list, max_length=30)
    reuse_lessons: list[Text] = Field(default_factory=list, max_length=30)
    follow_up: list[Text] = Field(default_factory=list, max_length=30)
    evidence_review_status: Literal['not_checked', 'self_reported_review'] = 'not_checked'


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _sha(value):
    return hashlib.sha256(_json(value).encode('utf-8')).hexdigest()


def validate_case(value):
    try:
        if not isinstance(value, dict) or len(_json(value).encode('utf-8')) > 100000:
            raise ValueError()
        model = CaseInput.model_validate(value)
    except (ValidationError, TypeError, ValueError):
        raise ValueError('사례 필드·길이를 확인하세요. 원시 데이터나 임의 recipe_links는 받지 않습니다') from None
    data = model.model_dump(exclude={'case_id', 'recipe_links'})
    data['evidence_review_status'] = 'not_checked'
    if data['status'] == 'reviewed':
        checks = data['validation_checks']
        if not checks or any(c['result'] == 'not_run' or not all(c[k].strip() for k in
                    ('evidence_ref', 'reviewer', 'reviewed_at')) for c in checks):
            raise ValueError('검토 상태에는 각 검증의 결과·근거 위치·검토 주체·시각이 필요합니다')
        try:
            if any(datetime.fromisoformat(c['reviewed_at'].replace('Z', '+00:00')).tzinfo is None for c in checks):
                raise ValueError()
        except ValueError:
            raise ValueError('검토 시각은 시간대가 있는 ISO 형식이어야 합니다') from None
        data['evidence_review_status'] = 'self_reported_review'
    elif data['status'] == 'executed_unverified' and not (data['analysis_artifacts'] or data['observed_results']):
        raise ValueError('실행 보고에는 산출물 위치나 관측 결과 요약이 필요합니다')
    elif data['status'] in ('needs_review', 'invalidated') and not (data['limitations'] or data['follow_up']):
        raise ValueError('재검토·무효 상태의 이유를 한계 또는 후속 항목에 남기세요')
    return data


def _canonical_path(path):
    resolved = Path(path).resolve()
    value = str(resolved)
    if os.name == 'nt' and value.startswith('\\\\?\\'):
        suffix = value[4:]
        if re.match(r'^[A-Za-z]:\\', suffix):
            return Path(suffix)
        if suffix.upper().startswith('UNC\\'):
            return Path('\\\\' + suffix[4:])
        raise ValueError('일반 Windows 로컬 드라이브 경로를 사용하세요')
    return resolved


def validate_store_directory(directory, bundle_root):
    raw = Path(directory).expanduser()
    if not raw.is_absolute() or str(raw).startswith(('\\\\', '//')):
        raise ValueError('회사 로컬 디스크의 절대 저장 경로를 지정하세요. UNC는 지원하지 않습니다')
    resolved = _canonical_path(raw)
    bundle = _canonical_path(bundle_root)
    if str(resolved).startswith(('\\\\', '//')) or (os.name == 'nt' and any(p.endswith((' ', '.')) for p in resolved.parts)):
        raise ValueError('네트워크 연결이나 모호한 Windows 경로는 저장 위치로 받지 않습니다')
    if resolved == resolved.parent or resolved.is_relative_to(bundle) or bundle.is_relative_to(resolved):
        raise ValueError('검색 묶음과 분리된 전용 사내 폴더가 필요합니다')
    if any('onedrive' in p.casefold() or p.casefold() in ('dropbox', 'googledrive', 'google drive', 'iclouddrive', 'box') for p in resolved.parts):
        raise ValueError('클라우드 동기화 폴더에는 사내 사례를 저장하지 않습니다')
    for name in ('OneDrive', 'OneDriveCommercial', 'OneDriveConsumer', 'GOOGLE_DRIVE', 'DROPBOX_HOME'):
        if os.environ.get(name) and resolved.is_relative_to(_canonical_path(os.environ[name])):
            raise ValueError('클라우드 동기화 경로와 분리하세요')
    if any((parent / '.git').exists() for parent in (resolved, *resolved.parents)):
        raise ValueError('Git 저장소 밖의 전용 사내 폴더를 사용하세요')
    return resolved


class AnalysisCaseStore:
    def __init__(self, directory, library):
        self.library = library
        self.requested_directory = Path(directory).expanduser() if directory else None
        self.directory = validate_store_directory(directory, library.root) if directory else None
        self.catalog_sha = library.info['snapshot_sha256']
        self.records = {r['id']: dict(deepcopy(r), kind=kind) for kind in ('recipes', 'references')
                        for r in library.catalog[kind]}

    @property
    def info(self):
        return {'enabled': self.directory is not None, 'storage_scope': 'configured_company_local_directory',
                'outbound_network_calls': False, 'results_returned_to_configured_client': True,
                'automatic_public_export': False,
                'evidence_verification': 'self_reported_not_independently_verified'}

    @contextmanager
    def _connection(self, write=False):
        if self.directory is None:
            raise ValueError('사내 사례 저장이 꺼져 있습니다. 회사 PC에서 ANALYSIS_RECIPE_CASES_DIR를 지정하세요')
        if validate_store_directory(self.requested_directory, self.library.root) != self.directory:
            raise ValueError('설정 이후 저장 경로가 바뀌었습니다')
        path = self.directory / 'analysis-cases.sqlite3'
        if not _canonical_path(path).is_relative_to(self.directory):
            raise ValueError('사내 DB가 지정 폴더 밖으로 연결돼 있습니다')
        if not write and not path.exists():
            yield None
            return
        if write:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(str(path) if write else path.as_uri() + '?mode=ro', uri=not write, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            if write:
                db.execute('BEGIN IMMEDIATE')
            app = db.execute('PRAGMA application_id').fetchone()[0]
            if not write and app == 0 and not db.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone():
                # Another process may have created the file but not committed its first schema.
                for _ in range(40):
                    time.sleep(0.025)
                    app = db.execute('PRAGMA application_id').fetchone()[0]
                    if app != 0: break
            if write and app == 0 and not db.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone():
                self._initialize(db)
            elif app != APP_ID or db.execute('PRAGMA user_version').fetchone()[0] != 1:
                raise ValueError('사내 사례 DB 형식이 다릅니다. 기존 파일을 덮어쓰지 않습니다')
            if write:
                self._refresh_search_index(db)
            if not write:
                db.execute('BEGIN')  # Current row, revision and links share one read snapshot.
            yield db
            if write:
                db.commit()
        except Exception:
            if write: db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _initialize(db):
        statements = [
            'CREATE TABLE cases(case_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, title TEXT, status TEXT, created_at TEXT, updated_at TEXT)',
            'CREATE TABLE case_revisions(case_id TEXT REFERENCES cases(case_id), revision INTEGER, body TEXT NOT NULL, digest TEXT NOT NULL, recorded_at TEXT, PRIMARY KEY(case_id,revision))',
            'CREATE TABLE case_links(case_id TEXT, revision INTEGER, record_id TEXT, PRIMARY KEY(case_id,revision,record_id), FOREIGN KEY(case_id,revision) REFERENCES case_revisions(case_id,revision))',
            'CREATE INDEX link_records ON case_links(record_id,case_id)',
            'CREATE TABLE save_requests(request_id TEXT PRIMARY KEY, digest TEXT, case_id TEXT, revision INTEGER)',
            'CREATE VIRTUAL TABLE cases_fts USING fts5(case_id UNINDEXED,title,question,context,lessons)',
            f'PRAGMA application_id={APP_ID}', 'PRAGMA user_version=1']
        for statement in statements: db.execute(statement)

    @staticmethod
    def _pending_search_rows(db):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='case_search_versions'").fetchone():
            return db.execute('SELECT case_id FROM cases').fetchall()
        return db.execute('SELECT c.case_id FROM cases c LEFT JOIN case_search_versions v ON v.case_id=c.case_id '
            'WHERE v.case_id IS NULL OR v.revision<>c.revision OR v.version<>?', (SEARCH_INDEX_VERSION,)).fetchall()

    @staticmethod
    def _index_case(db, case_id, revision, data):
        context = data['conditions'] + data['adaptations'] + data['tags']
        context += [link['title'] for link in data['recipe_links']]
        lessons = data['reuse_lessons'] + data['limitations'] + data['observed_results'] + data['follow_up']
        lessons += [check[key] for check in data['validation_checks']
                    for key in ('check', 'note', 'evidence_ref', 'reviewer')]
        db.execute('DELETE FROM cases_fts WHERE case_id=?', (case_id,))
        db.execute('INSERT INTO cases_fts VALUES(?,?,?,?,?)',
            (case_id, data['title'], data['question'], '\n'.join(context), '\n'.join(lessons)))
        db.execute('INSERT OR REPLACE INTO case_search_versions VALUES(?,?,?)',
                   (case_id, revision, SEARCH_INDEX_VERSION))

    def _refresh_search_index(self, db):
        db.execute('CREATE TABLE IF NOT EXISTS case_search_versions('
                   'case_id TEXT PRIMARY KEY REFERENCES cases(case_id),revision INTEGER,version INTEGER)')
        for row in self._pending_search_rows(db):
            current = self._fetch(db, row['case_id'])
            self._index_case(db, row['case_id'], current['revision'], current['case'])

    def _links(self, recipe_ids):
        if (not isinstance(recipe_ids, list) or not 1 <= len(recipe_ids) <= 20
                or any(not isinstance(i, str) or i not in self.records for i in recipe_ids)):
            raise ValueError('현재 승인 라이브러리의 자료 ID를 1~20개 지정하세요')
        return [{'record_id': i, 'kind': self.records[i]['kind'], 'title': self.records[i]['title'],
                 'source_url': self.records[i]['source_url'], 'catalog_sha256': self.catalog_sha}
                for i in dict.fromkeys(recipe_ids)]

    @staticmethod
    def _identity(case_id, revision=None):
        if not isinstance(case_id, str) or not re.fullmatch(r'case_[0-9a-f]{32}', case_id):
            raise ValueError('분석 사례 ID 형식이 다릅니다')
        if revision is not None and (type(revision) is not int or revision < 1):
            raise ValueError('양의 정수 revision을 지정하세요')

    @staticmethod
    def _fetch(db, case_id, revision=None):
        current = db.execute('SELECT * FROM cases WHERE case_id=?', (case_id,)).fetchone()
        if current is None: raise ValueError('해당 사내 분석 사례가 없습니다')
        revision = current['revision'] if revision is None else revision
        row = db.execute('SELECT * FROM case_revisions WHERE case_id=? AND revision=?', (case_id, revision)).fetchone()
        if row is None: raise ValueError('해당 사례 판본이 없습니다')
        data = json.loads(row['body'])
        if _sha(data) != row['digest']: raise ValueError('사례 기록이 변경됐습니다. DB를 확인하세요')
        history = [dict(r) for r in db.execute('SELECT revision,digest,recorded_at FROM case_revisions WHERE case_id=? ORDER BY revision', (case_id,))]
        return {'case_id': case_id, 'revision': revision, 'is_current': revision == current['revision'],
                'case': data, 'content_sha256': row['digest'], 'recorded_at': row['recorded_at'],
                'created_at': current['created_at'], 'history': history,
                'evidence_verification': 'self_reported_not_independently_verified',
                'analysis_execution_verified': False, 'idempotent': False}

    def _repeated(self, db, request_id, digest, legacy_digest=None):
        row = db.execute('SELECT * FROM save_requests WHERE request_id=?', (request_id,)).fetchone()
        if row is None: return None
        if row['digest'] not in (digest, legacy_digest): raise ValueError('같은 request_id에 다른 내용이 들어왔습니다')
        return dict(self._fetch(db, row['case_id'], row['revision']), idempotent=True)

    def save(self, case, recipe_ids, request_id, *, case_id=None, expected_revision=None):
        data = validate_case(case)
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', request_id):
            raise ValueError('중복 방지를 위한 request_id를 영문·숫자·_- 8~80자로 지정하세요')
        if case_id is None:
            if expected_revision is not None or recipe_ids is None:
                raise ValueError('새 사례는 참고 자료 ID가 필요하며 revision은 지정하지 않습니다')
        else:
            self._identity(case_id, expected_revision)
            if expected_revision is None: raise ValueError('수정에는 현재 expected_revision이 필요합니다')
        digest = _sha({'case': data, 'recipe_ids': recipe_ids, 'case_id': case_id, 'expected_revision': expected_revision})
        legacy_digest = None
        if data['status'] != 'reviewed' and case.get('evidence_review_status') == 'self_reported_review':
            # Recognize the exact v2 request receipt while keeping its original immutable body.
            legacy_digest = _sha({'case': {**data, 'evidence_review_status': 'self_reported_review'},
                'recipe_ids': recipe_ids, 'case_id': case_id, 'expected_revision': expected_revision})
        previous = None
        with self._connection() as db:
            if db is not None:
                repeated = self._repeated(db, request_id, digest, legacy_digest)
                if repeated: return repeated
                if case_id: previous = self._fetch(db, case_id)
            elif case_id:
                raise ValueError('수정할 사례가 없습니다')
        links = previous['case']['recipe_links'] if recipe_ids is None else self._links(recipe_ids)
        data['recipe_links'] = deepcopy(links)
        now = datetime.now(timezone.utc).isoformat()
        with self._connection(write=True) as db:
            repeated = self._repeated(db, request_id, digest, legacy_digest)
            if repeated: return repeated
            if case_id:
                current = db.execute('SELECT revision FROM cases WHERE case_id=?', (case_id,)).fetchone()
                if current is None or current['revision'] != expected_revision:
                    raise ValueError('사례가 다른 판본으로 변경됐습니다. 최신 revision을 조회하세요')
                old = self._fetch(db, case_id)['case']
                omitted = [key for key, value in old.items()
                    if key not in case and key not in ('recipe_links', 'evidence_review_status')
                    and value and data.get(key) != value]
                for field, identity in (('validation_checks', ('check',)),
                                        ('analysis_artifacts', ('label', 'location'))):
                    for index, (raw_item, item) in enumerate(zip(case.get(field, []), data[field])):
                        retained = [p for p in old[field] if all(p[k] == item[k] for k in identity)]
                        if retained:
                            omitted += [f'{field}[{index}].{key}' for prior in retained for key, value in prior.items()
                                if key not in raw_item and value and item.get(key) != value]
                if omitted:
                    raise ValueError('기존 항목을 생략하면 지워질 수 있습니다: ' + ', '.join(dict.fromkeys(omitted))
                        + '. 최신 사례 전체에서 recipe_links를 빼고 수정하세요. 삭제는 빈 값으로 명시하세요')
                revision = expected_revision + 1
                db.execute('UPDATE cases SET revision=?,title=?,status=?,updated_at=? WHERE case_id=?',
                           (revision, data['title'], data['status'], now, case_id))
            else:
                case_id, revision = 'case_' + uuid4().hex, 1
                db.execute('INSERT INTO cases VALUES(?,?,?,?,?,?)', (case_id, revision, data['title'], data['status'], now, now))
            db.execute('INSERT INTO case_revisions VALUES(?,?,?,?,?)', (case_id, revision, _json(data), _sha(data), now))
            db.executemany('INSERT INTO case_links VALUES(?,?,?)', [(case_id, revision, r['record_id']) for r in links])
            self._index_case(db, case_id, revision, data)
            db.execute('INSERT INTO save_requests VALUES(?,?,?,?)', (request_id, digest, case_id, revision))
            return self._fetch(db, case_id)

    def get(self, case_id, revision=None):
        self._identity(case_id, revision)
        with self._connection() as db:
            if db is None: raise ValueError('저장된 사내 사례가 없습니다')
            return self._fetch(db, case_id, revision)

    def search(self, query='', *, recipe_id=None, status=None, limit=5):
        if (not isinstance(query, str) or len(query) > 500 or type(limit) is not int or not 1 <= limit <= 20
                or (status is not None and status not in STATES)
                or (recipe_id is not None and (not isinstance(recipe_id, str) or not re.fullmatch('[0-9a-f]{12}', recipe_id)))):
            raise ValueError('검색어·자료 ID·상태·결과 수(1~20)를 확인하세요')
        tokens = list(dict.fromkeys(re.findall(r'\w+', unicodedata.normalize('NFKC', query).casefold())))
        if len(tokens) > 20: raise ValueError('검색 핵심어는 20개 이하로 줄이세요')
        response = {'results': [], 'search_scope': 'company_internal_latest_text_and_historical_recipe_links',
                    'ranking': 'sqlite_fts5_bm25_prefix', 'external_search_executed': False,
                    'next_step': 'get_analysis_case',
                    'detail_guidance': '검색은 후보 목록입니다. 활용 전 상세 조건·검증·한계·출처를 조회하세요. '
                        '과거 연결은 matched_recipe_revisions의 판본을 조회하세요'}
        with self._connection() as db:
            pending = db is not None and bool(self._pending_search_rows(db))
        if pending:
            # Upgrade only derived search data; canonical revisions and links are immutable.
            with self._connection(write=True):
                pass
        with self._connection() as db:
            if db is None or (query.strip() and not tokens): return response
            conditions, args = [], []
            join, rank = '', 'c.updated_at DESC,c.case_id'
            if tokens:
                join = ' JOIN cases_fts f ON f.case_id=c.case_id'
                conditions.append('cases_fts MATCH ?')
                args.append(' AND '.join('"' + token + '"*' for token in tokens))
                rank = 'bm25(cases_fts,0,8,5,3,2),c.updated_at DESC,c.case_id'
            if status:
                conditions.append('c.status=?'); args.append(status)
            if recipe_id:
                conditions.append('EXISTS(SELECT 1 FROM case_links l WHERE l.case_id=c.case_id AND l.record_id=?)'); args.append(recipe_id)
            where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
            rows = db.execute('SELECT c.case_id,c.revision FROM cases c' + join + where + ' ORDER BY ' + rank + ' LIMIT ?', (*args, limit)).fetchall()
            for row in rows:
                item = self._fetch(db, row['case_id'])
                data = item['case']
                revisions = [r[0] for r in db.execute('SELECT revision FROM case_links WHERE case_id=? AND record_id=? ORDER BY revision', (row['case_id'], recipe_id))] if recipe_id else []
                response['results'].append({'case_id': row['case_id'], 'revision': row['revision'], 'title': data['title'],
                    'question': data['question'][:500], 'status': data['status'], 'recipe_links': data['recipe_links'],
                    'matched_recipe_revisions': revisions, 'analysis_execution_verified': False})
        return response
