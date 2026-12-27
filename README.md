# 분석 레시피 에이전트

분석 사례를 찾아 검토하고, 적용 범위와 원문 출처를 남기는 로컬 도구입니다. 검색 웹에서 자료를 직접 찾을 수도 있고, 사용하는 대화 앱에 연결해 자료를 바탕으로 분석 계획을 제안받을 수도 있습니다. 설치하면 합성 실험 배정 레시피와 이벤트 로그 정합성 참고자료로 먼저 연습할 수 있습니다.

[설치와 첫 검색](#설치) · [내 모델에 연결](#mcp로-검토하고-출처-남기기) · [검색 웹 배포](#검색-웹을-직접-띄우기) · [분류와 수록 기준](#글-분류와-수록-기준)

[배포 구성과 검증 방법](docs/release_review.md)

## 설치

Python 3.11과 Node.js를 준비하세요. 이 공개 저장소는 GitHub 로그인 없이 복제하거나 다운로드할 수 있습니다. [소스 ZIP 다운로드](https://github.com/cwk20011/analysis-recipe-agent-public/archive/refs/heads/main.zip)

```sh
git clone https://github.com/cwk20011/analysis-recipe-agent-public.git
cd analysis-recipe-agent-public
```

저장소 폴더 또는 ZIP을 푼 폴더에서 아래 명령을 실행합니다. 예제 검색에는 모델 API 키가 필요 없습니다. 마지막 명령은 설치한 컴퓨터에서 검색 웹을 시작합니다.

**macOS·Linux**

```sh
python3.11 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python tools/check_installation.py
./.venv/bin/python src/web_app.py
```

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools/check_installation.py
.\.venv\Scripts\python.exe src/web_app.py
```

명령을 실행한 컴퓨터에서 아래 주소를 브라우저 주소창에 입력하세요. 터미널에 표시되는 `127.0.0.1`과 `localhost`는 모두 현재 컴퓨터를 가리킵니다.

| 화면 | 실행 후 주소창에 입력할 주소 |
|---|---|
| 자료 검색 | `http://localhost:18765/` |
| 브라우저 사용 가이드 | `http://localhost:18765/guide.html` |

검색 화면에서 `실험 배정 비율 불일치` 또는 `로그 정합성 이벤트 계약`을 찾아 보세요. 자료 카드에서 합성 예제의 원문을 열 수 있습니다.

## 검색 웹을 직접 띄우기

검색 웹은 설치한 컴퓨터에서 바로 열 수 있습니다. 자기 주소에서 공유하고 싶다면 아래 명령으로 정적 파일을 만든 뒤 원하는 호스팅에 올립니다. 산출물에는 HTML, CSS, JavaScript, `catalog.json`, 합성 예제 원문, 사용 가이드와 MIT 라이선스 고지가 들어 있습니다. 검색은 브라우저에서 BM25로 실행되며 별도 검색 서버나 모델 API 키가 필요 없습니다.

```sh
python tools/export_site.py --demo --out dist/static-web
python -m http.server 8080 --bind 127.0.0.1 --directory dist/static-web
```

위 미리보기 명령을 실행한 컴퓨터에서 `http://localhost:8080/`을 주소창에 입력하면 두 예제와 **사용 가이드**를 볼 수 있습니다. 다른 사람에게 접속 주소를 공유하려면 `dist/static-web`의 파일을 GitHub Pages 같은 정적 호스팅에 올립니다. 자산과 예제 링크는 저장소 이름이 붙은 하위 경로에서도 열립니다.

직접 정리한 자료를 공유할 경우 `fixtures/public_demo/catalog.json`의 `recipes`·`references` 구조를 참고해 공개할 자료만 담은 별도 JSON을 만들고, `python tools/export_site.py --catalog 내카탈로그.json --out dist/my-web`으로 내보냅니다. 출력의 `catalog.json`은 사이트 방문자가 읽을 수 있으므로 자료 전체의 공유 범위를 확인합니다. 모델 키는 로컬 환경변수로 설정합니다. 원문·판정·검토 기록을 쌓는 운영 폴더와 공개 소스 작업 폴더를 별도로 사용하세요. 정적 검색 웹과 대화 앱에 연결하는 MCP의 검토·재검색·답변 흐름은 각각 실행합니다.

## 공개 카탈로그

공개 검토를 거친 이 버전의 자료를 포함한 고정 배포본입니다.

동봉한 [자료 묶음](data/review-catalog.json)에는 공개 원문을 바탕으로 프로젝트에서 정리한 레시피 38편과 방법론 참고자료 29편이 들어 있습니다. 레시피는 원문이 보고한 결과와 다른 상황에서 활용할 절차를 구분합니다. 참고자료에는 적용 절차와 자료의 한계를 함께 넣었습니다.

검색 웹은 가상환경에서 아래 명령으로 확인할 수 있습니다.

```sh
python tools/export_site.py --catalog data/review-catalog.json --out dist/review-web
python -m http.server 8080 --bind 127.0.0.1 --directory dist/review-web
```

대화 앱에서도 이 묶음을 검색하려면 `python tools/setup_desktop_search.py --check --review-catalog`로 확인한 뒤 `python tools/setup_desktop_search.py --print-config --review-catalog`의 설정을 사용합니다. 웹과 이 MCP 설정은 BM25를 사용합니다. 아래 선택형 하이브리드 설정은 합성 예제용입니다. 코드와 합성 예제는 MIT를 적용합니다. 67편 중 자체 작성한 요약·절차·활용 방법·한계는 CC BY 4.0을 적용합니다. [라이선스 범위와 저작자 표시](LICENSE_SCOPE.md)

## MCP로 검토하고 출처 남기기

Hermes Agent나 Claude Desktop처럼 로컬 MCP를 지원하는 앱에 검색 도구를 등록합니다. 앱에서 고른 모델이 질문을 해석하고 자료를 검토합니다. 레시피 도구는 저장 자료 검색, 재검색 기록, 출처 확인을 제공합니다.

위 가상환경의 Python으로 `tools/setup_desktop_search.py --print-config`를 실행합니다. 출력의 명령과 인자를 사용 중인 앱의 로컬 MCP(stdio) 설정에 추가합니다. 설정 형식은 앱에 맞춥니다. 모델은 그 앱에 평소 사용하는 방식으로 연결합니다. 앱이 로컬 MCP 도구 호출을 지원하는지와 새 대화에서 실제 호출이 일어나는지 확인합니다.

다음 질문을 보내 첫 검색 → 관련 자료 검토 → 최종 출처까지 확인하세요.

> 실험 배정 비율 불일치를 어떻게 점검하나요? 저장 자료에서 찾아 실제 배정과 이벤트 기록 차이를 설명하고, 확인한 원문 링크와 예제의 한계를 알려주세요.

MCP 도구를 직접 사용한다면 `begin_library_research`에서 후보를 받고 `review_library_research`에 실제 선택한 ID와 판단을 전달합니다. `render_research_answer`의 Markdown을 받아 `check_research_answer`로 출처와 활용 범위를 검사할 수 있습니다. 적절한 자료가 없으면 부족한 점을 밝힙니다. 출처가 무작위 실험이어야 한다면 `source_design`에 `randomized_experiment`를 지정하고 질문 전체와 검색용으로 정리한 `search_query`를 함께 유지합니다. 이어서 검색할 때 `previous_search_id`를 전달하면 처음 지정한 출처 조건이 이어집니다.

## 선택 · 로컬 CPU 하이브리드

웹과 기본 MCP는 BM25로 검색합니다. BM25 결과에 로컬 임베딩으로 찾은 추가 검토 후보를 더하려면 하이브리드 MCP를 사용합니다. 같은 가상환경에서 아래 파일을 설치하고 MiniLM 모델을 한 번 명시적으로 받습니다. 다운로드할 때 질문을 전송하지 않습니다. 이후에는 검색에 모델 API 키가 필요 없으며 CPU에서 실행합니다.

```sh
python -m pip install -r requirements-search.txt
python tools/setup_hybrid_trial.py --download-model
```

배포 파일에 `data/hybrid-public-index.json`이 없으면 `python tools/build_demo_index.py`로 동봉한 합성 예제만 색인합니다. 같은 이름의 기존 색인은 생성기가 덮어쓰지 않습니다. `python tools/check_installation.py --hybrid`로 실제 검색과 최종 출처를 점검하고, `python tools/setup_hybrid_trial.py --print-config`가 출력한 MCP 설정으로 교체합니다. 이 절의 `python`은 앞서 만든 가상환경의 Python을 사용합니다.

## 글 분류와 수록 기준

[질문 유형표](config/question_types.yaml)는 A 계열 11개 분석 업무와 D 계열 8개 데이터 과학 방법을 정의합니다. 유형마다 적용 기준과 수록 사례를 확인할 수 있습니다. 예를 들어 실험 효과를 해석하고 분산 감소 방법까지 검증한 Etsy 사례에는 A02(실험 설계·분석)와 D01(인과추론·실험 방법론)을 함께 붙입니다.

- **자동 심사**에서는 모델에 글의 분석 내용으로 뒷받침되는 태그를 0~3개 제안하도록 요청합니다. 레시피 기준을 충족해도 제안할 유형이 없으면 검토 대기로 보냅니다.
- **실제 수록**에서는 원문에서 각각 뒷받침되는 유형을 복수로 함께 기록할 수 있습니다. 공개 카탈로그에는 네 가지 태그가 붙은 자료도 있습니다. 검색 결과 카드에서는 처음 세 태그를, 자료 상세 화면에서는 전체 태그를 볼 수 있습니다.

심사 모델은 `prompts/judge.md`에 따라 네 가지를 판단합니다.

1. 사용자·제품·사업 운영·데이터 검증·분석 방법의 범위 안인가?
2. 구체적인 분석 질문을 다루는가?
3. 실제 회사·외부 공개 데이터 또는 방법을 검증한 시뮬레이션·벤치마크를 사용하는가?
4. 그 질문에 답하는 정량 결과가 있는가? 근거 인용에 숫자로 적은 결과가 있어야 합니다. 숫자의 의미와 분석 질문의 관계는 원문 검토에서 확인합니다.

모델이 낸 후보 판정은 원문과 대조해 수록을 결정합니다. 본문 밖의 표·그래프에도 결과가 있으면 확인합니다. 방법론은 유용하지만 레시피의 결과 기준을 충족하지 못하는 글은 별도 검토를 거쳐 참고자료로 수록할 수 있습니다. 근거·유형이 불확실하면 검토 대기로, 범위 밖이거나 필수 기준 미충족이 명확하면 제외로 처리합니다.

## 내 자료에 사용할 심사 모델 선택하기

글 심사를 설정하려면 `config/public_judges.example.yaml`을 같은 폴더의 `public_judges.yaml`로 복사합니다. `judges`에 사용할 모델을 설정하고 `active`에 그 이름을 두 개 넣습니다. 이름과 모델 ID는 서로 달라야 합니다. OpenAI 호환 API, Anthropic API, Claude Code CLI, Codex CLI, 로컬 Ollama 경로를 사용할 수 있습니다. API 키는 `.env.example`을 참고해 로컬 `.env` 또는 환경변수에 넣고, CLI를 선택했다면 해당 CLI의 인증을 완료합니다. 로컬 설정 복사본과 `.env`는 Git 추적에서 제외됩니다. 예제 검색은 심사 모델을 정하기 전에도 시작할 수 있습니다.

아래 명령의 `python`은 설치한 가상환경의 Python입니다. `ARTICLE_ID`를 수집한 글의 실제 ID로 바꿉니다. `plan`은 모델을 호출하지 않습니다. 두 번째 명령의 `--max-calls 2`는 이 도구가 예약하는 심사 실행 횟수의 상한입니다. API 어댑터의 자동 재시도는 끕니다. CLI 내부의 요청 수와 실제 요금은 제공자가 관리합니다. 사용하는 제공자의 과금과 본문 전송 범위를 확인한 뒤 실행하세요.

```sh
python tools/run_pipeline.py plan --ids ARTICLE_ID
python tools/run_pipeline.py run --run-id first-screen --ids ARTICLE_ID --allow-paid --max-calls 2
```

두 모델 모두 같은 원문과 기준으로 후보 판정을 내리면 `awaiting_recipe`가 됩니다. 후보 판정 뒤 원문을 직접 읽고 초안을 `data/review/draft.json`에 작성한 다음 `data/review/review.json`에 검토 내용을 기록합니다. 이 폴더는 Git에서 제외됩니다. 초안과 검토 기록은 필요할 때 폴더를 만들어 보관하세요. `reviews` 배열에 글 ID(`id`), 프로젝트 기준 초안 경로(`draft`), `source_url`, UTF-8 수집 본문의 `raw_text_sha256`, `recipe_sha256`, `checked_by`, `checked_at`(YYYY-MM-DD)을 적습니다. `source_check`에는 `url`, `method: "live_source_read"`, 확인 내용 `note`를 둡니다. 연구 설계(`design`)와 한계(`limitations`)를 쓰고, `claims`에 초안의 결과별 0부터 시작하는 `index`, 원문 문자 범위 `start`·`end`, 부호와 단위를 함께 적은 수치 문자열 배열 `numbers`(예: `["-3%"]`), 적용 범위를 설명하는 `interpretation`을 기록합니다. 허용하는 설계와 이미지 결과 필드는 `src/recipe_review.py`의 `validate_review`에서 확인할 수 있습니다. 초안 해시는 `python src/recipe_approvals.py --hash data/review/draft.json`으로 계산합니다. 공백이나 한글 조사처럼 표기만 다른 경우는 같은 수치로 비교합니다. 단위와 배율은 별도로 확인하며, 복합 단위나 범위와 부호가 모호한 표현은 원문을 추가로 검토합니다.

표·그래프 확인 대기(`awaiting_visual_review`)에서는 `python tools/inspect_visual_evidence.py --help`의 `scan`, `inspect`, `record`를 사용해 현재 원문과 확인한 이미지를 연결합니다. 실제 이미지의 전사 내용과 해석을 구분해 기록한 뒤 심사 계획을 다시 확인합니다.

```sh
python tools/run_reviewed_batch.py --manifest data/review/review.json --run-id reviewed-01
python tools/run_reviewed_batch.py --manifest data/review/review.json --run-id reviewed-01 --execute
```

첫 명령은 검토 기록과 후보 합의를 확인합니다. 두 번째 명령은 같은 조건을 다시 검사해 레시피를 저장하고 로컬 웹 산출물을 만듭니다. 판정 불일치·오류·본문 또는 이미지 근거 부족은 검토 대기에 남습니다. 방법론 참고자료의 수록은 사람 검토를 거칩니다. 모델 설정을 바꾸면 이전 조합의 실행을 재개할 수 없으며, 이미 수록된 글에는 당시의 모델과 입력 기록이 보존됩니다.

## 직접 수집한 사례 사용하기

수집하려는 공개 피드를 `config/sources.example.yaml` 형식으로 같은 폴더의 `sources.yaml`에 설정합니다. 이 로컬 파일은 Git 추적에서 제외됩니다. `src/collect.py --help`와 `tools/run_pipeline.py --help`를 확인한 뒤 실행할 수 있습니다. 승인 절차로 수록한 본인 자료를 보려면 웹 서버를 실행할 때 환경변수 `ANALYSIS_RECIPE_DISABLE_DEMO=1`을 지정합니다. 동봉된 MCP 스냅샷은 합성 예제를 사용하며, 수집한 본인 자료는 웹에서 확인할 수 있습니다. 개인 자료 모드에서도 검색은 기본적으로 로컬에서만 실행됩니다. HTTP 연구 API나 별도 연구 MCP에서 Exa를 쓰려면 시작할 때 `allow_web=true`를 명시하고, 검토 요청에 민감정보를 뺀 별도 `web_query`를 전달해야 합니다.

[레시피 적용 원칙](docs/release_recipe_adaptation.md) · [MIT 라이선스](LICENSE) · [라이선스 적용 범위](LICENSE_SCOPE.md). 배포용 검증 기록과 포함 파일 해시는 `release-manifest.json`에 있습니다.
