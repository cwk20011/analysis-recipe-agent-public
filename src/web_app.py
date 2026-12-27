"""승인된 레시피 라이브러리를 로컬 브라우저에서 조회한다."""
from __future__ import annotations
import json
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import shared_search
from shared_search import search_library
from recipe_search import load_records, load_question_types
from reference_search import load_references
from research_flow import flow
from source_design import RANDOMIZED_EXPERIMENT, filter_source_design, infer_source_design
from hybrid_scope import unsupported_search

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'web'
SEMANTIC_MODE = False
ASSETS = {'/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'), '/style.css': ('style.css', 'text/css; charset=utf-8')}
ASSETS.update({
    '/guide.html': ('guide.html', 'text/html; charset=utf-8'),
    '/demo/experiment-allocation.html': ('demo/experiment-allocation.html', 'text/html; charset=utf-8'),
    '/demo/tracking-integrity.html': ('demo/tracking-integrity.html', 'text/html; charset=utf-8'),
})


def catalog():
    demo = shared_search.public_demo_catalog()
    if demo is not None:
        return {**demo, 'question_types': load_question_types()}
    recipes = load_records()
    references = [{k: v for k, v in r.items() if k != 'keywords'} for r in load_references()]
    return {'recipes': recipes, 'references': references, 'question_types': load_question_types()}


class Handler(BaseHTTPRequestHandler):
    def local_request(self):
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        origin = self.headers.get('Origin')
        if self.headers.get('Host') in allowed and (not origin or origin in {'http://' + h for h in allowed}):
            return True
        self.json_response(403, {'error': '허용되지 않은 요청 출처입니다.'})
        return False

    def do_POST(self):
        if not self.local_request():
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 65536 or self.headers.get_content_type() != 'application/json':
                raise ValueError('JSON 요청은 최대 64KB입니다')
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError('JSON 객체를 전달하세요')
            if self.path == '/api/research/start':
                allow_web = body.get('allow_web', False)
                if not isinstance(allow_web, bool):
                    raise ValueError('웹 검색 허용 여부는 true 또는 false로 입력하세요')
                result = flow.begin(body['question'], body.get('question_types'), body.get('limit', 5),
                                    allow_web and shared_search.public_demo_catalog() is None,
                                    previous_search_id=body.get('previous_search_id'),
                                    retry_aspects=body.get('retry_aspects'),
                                    source_design=body.get('source_design'), search_query=body.get('search_query'))
            elif self.path == '/api/research/review':
                result = asyncio.run(flow.review(body['search_id'], body['recipe_ids'], body['reference_ids'],
                                                 body['sufficient'], body['reason'], body.get('web_query'), body.get('partial_reviews')))
            elif self.path == '/api/research/render':
                result = flow.render(body['search_id'], body['answer'], body['source_ids'])
            else:
                self.json_response(404, {'error': '요청한 API가 없습니다.'})
                return
            self.json_response(200, result)
        except (ValueError, KeyError, TypeError):
            self.json_response(400, {'error': '요청 값이나 검색 단계가 올바르지 않습니다.'})
        except Exception:
            self.json_response(500, {'error': '검색 흐름을 실행하지 못했습니다.'})

    def respond(self, status, content_type, body):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(body)

    def json_response(self, status, data):
        self.respond(status, 'application/json; charset=utf-8', json.dumps(data, ensure_ascii=False).encode('utf-8'))

    def do_GET(self):
        if not self.local_request():
            return
        url = urlparse(self.path)
        if url.path in ASSETS:
            name, mime = ASSETS[url.path]
            asset = WEB / name
            if asset.is_file():
                self.respond(200, mime, asset.read_bytes())
            else:
                self.json_response(404, {'error': '요청한 페이지가 없습니다.'})
            return
        try:
            if url.path == '/api/catalog':
                self.json_response(200, catalog())
                return
            if url.path == '/api/search':
                params = parse_qs(url.query)
                question = params.get('q', [''])[0]
                types = params.get('type', [])
                design = params.get('source_design', [None])[0]
                if design not in (None, RANDOMIZED_EXPERIMENT):
                    raise ValueError('지원하는 source_design은 randomized_experiment입니다')
                scoped = unsupported_search(question)
                if scoped is not None:
                    self.json_response(200, scoped)
                    return
                if SEMANTIC_MODE:
                    try:
                        from semantic_search import search
                        result = search(question, types or None, 5)
                    except ValueError:
                        raise
                    except Exception:
                        self.json_response(503, {'error': '의미 검색을 실행하지 못했습니다. 검색 결과가 없다는 뜻은 아닙니다.'})
                        return
                else:
                    result = search_library(question, types or None, 5)
                self.json_response(200, filter_source_design(result, design or infer_source_design(question), set()))
                return
            self.json_response(404, {'error': '요청한 페이지를 찾을 수 없습니다.'})
        except ValueError as exc:
            self.json_response(400, {'error': str(exc)})
        except Exception:
            self.json_response(500, {'error': '자료를 불러오지 못했습니다. 서버 상태를 확인해주세요.'})


def main():
    global SEMANTIC_MODE
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--semantic', action='store_true', help='설치된 로컬 모델로 의미 검색')
    args = parser.parse_args()
    SEMANTIC_MODE = args.semantic
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print(f'분석 레시피 검색: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
