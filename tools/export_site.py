"""라이브러리와 공통 검색 코드를 정적 웹 폴더로 내보낸다."""
import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from shared_search import load_catalog
from web_app import catalog


def export(out: Path, source=None, question_types=None, web_dir=None, *, portable=False):
    source = load_catalog() if source is None else source
    web = web_dir or ROOT / 'web'
    if source['_errors']:
        raise RuntimeError('자료를 읽지 못해 불완전한 사이트를 만들지 않습니다.')
    data = catalog() if question_types is None else {'question_types': question_types}
    data.update(source)
    app = (web / 'app.js').read_text(encoding='utf-8')
    before = "const response = await fetch('/api/search?' + params); const data = await response.json(); if (!response.ok) throw new Error(data.error || '검색에 실패했습니다.');"
    after = "const data = searchLibrary(state.catalog, state.query, state.type ? [state.type] : [], 5);"
    if app.count(before) != 1 or app.count("fetch('/api/catalog')") != 1:
        raise RuntimeError('웹 코드 형식이 변경되어 사이트 변환을 중단했습니다.')
    catalog_url = './catalog.json' if portable else '/catalog.json'
    app = app.replace(before, after).replace("fetch('/api/catalog')", f"fetch('{catalog_url}')")
    app = app.replace('검색 결과는 관련성 확인이 필요합니다. 저장된 자료 중 종류별 최대 5개를 표시합니다.',
                      '공통 주제어 검색 결과입니다. 관련성을 확인해 주세요. 종류별 최대 5개를 표시합니다.')
    html = (web / 'index.html').read_text(encoding='utf-8')
    marker = '<script src="/app.js" defer></script>'
    if html.count(marker) != 1:
        raise RuntimeError('웹 HTML 형식이 변경되어 사이트 변환을 중단했습니다.')
    if portable:
        app = app.replace('new URL(item.source_url)', 'new URL(item.source_url, document.baseURI)')
        html = html.replace('href="/style.css"', 'href="./style.css"')
        html = html.replace(marker, '<script src="./search.js" defer></script><script src="./app.js" defer></script>')
        html = html.replace('<div class="topbar-actions">',
                            '<div class="topbar-actions"><a href="./guide.html">사용 가이드</a>')
        html = html.replace('</body>', '  <footer><a href="./LICENSE">MIT 라이선스</a> · '
                            '<a href="./LICENSE_SCOPE.md">라이선스 적용 범위</a></footer>\n</body>')
    else:
        html = html.replace('내 라이브러리</span>', '비공개 시험판 · 자료는 배포 시점 기준</span>')
        html = html.replace(marker, '<script src="/search.js" defer></script>' + marker)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'catalog.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    (out / 'search.js').write_bytes((web / 'search_core.js').read_bytes())
    (out / 'style.css').write_bytes((web / 'style.css').read_bytes())
    (out / 'app.js').write_text(app, encoding='utf-8')
    (out / 'index.html').write_text(html, encoding='utf-8')
    print('정본 자료와 공통 검색 코드로 사이트 파일을 생성했습니다.')


def export_portable(out: Path, catalog_path: Path | None = None):
    from desktop_search import REVIEW_CATALOG_KIND, validate_catalog
    from recipe_search import load_question_types

    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ValueError('정적 출력은 새 폴더 또는 빈 폴더에 생성합니다.')

    demo = catalog_path is None
    path = ROOT / 'fixtures/public_demo/catalog.json' if demo else catalog_path
    catalog_data = json.loads(path.read_text(encoding='utf-8'))
    review_catalog = isinstance(catalog_data, dict) and catalog_data.get('catalog_kind') == REVIEW_CATALOG_KIND
    validate_catalog(catalog_data, public_demo=demo, public_review=review_catalog)
    source = {kind: catalog_data[kind] for kind in ('recipes', 'references')}
    source['_errors'] = {}
    demo_pages = {}
    if demo:
        for rows in (source['recipes'], source['references']):
            for row in rows:
                page = urlsplit(row['source_url']).path.lstrip('/')
                row['source_url'] = './' + page
                demo_pages[page] = (ROOT / 'web' / page).read_text(encoding='utf-8').replace('href="/"', 'href="../"')

    export(out, source=source, question_types=load_question_types(), portable=True)
    (out / 'guide.html').write_bytes((ROOT / 'web/guide.html').read_bytes())
    for name in ('LICENSE', 'LICENSE_SCOPE.md', 'LICENSE-CATALOG.md'):
        (out / name).write_bytes((ROOT / name).read_bytes())
    for page, html in demo_pages.items():
        target = out / page
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding='utf-8')


if __name__ == '__main__':
    from settings import is_public_release

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--demo', action='store_true', help='동봉한 합성 예제로 독립형 정적 웹을 만듭니다.')
    mode.add_argument('--catalog', type=Path, help='웹 방문자에게 공개할 자료를 담은 JSON을 명시합니다.')
    parser.add_argument('--out', type=Path, help='정적 파일 출력 경로')
    args = parser.parse_args()
    if args.demo or args.catalog or is_public_release(ROOT):
        export_portable(args.out or Path('dist/static-web'), args.catalog)
    else:
        export(args.out or ROOT / 'sites' / 'recipe-search' / 'dist')
