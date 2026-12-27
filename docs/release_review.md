# 배포 구성과 검증 방법

이 저장소의 공개 배포본에는 검색·심사 코드, 합성 예제와 공개 카탈로그가 포함됩니다. 현재 [배포 매니페스트](../release-manifest.json)에 `publication_ready: true`로 표시되어 있습니다.

| 확인할 부분 | 볼 파일과 확인할 내용 |
|---|---|
| 설치와 검색 | [README](../README.md)에서 기본 예제, 검색 웹 내보내기, MCP 연결 순서를 확인합니다. `localhost`와 `127.0.0.1`은 설치한 컴퓨터의 검색 서버 주소입니다. |
| 모델과 수집 소스 | [심사 모델 예시](../config/public_judges.example.yaml)와 [수집 소스 예시](../config/sources.example.yaml)의 기본 목록은 비어 있습니다. [환경변수 예시](../.env.example)에는 키 이름이 들어 있습니다. |
| 글 분류와 심사 | [질문 유형표](../config/question_types.yaml)의 19개 유형과 사례, [심사 프롬프트](../prompts/judge.md)의 근거·검토 대기 기준을 확인합니다. |
| 레시피와 참고자료 | [공개 카탈로그](../data/review-catalog.json)에 레시피 38편과 참고자료 29편이 있습니다. 프로젝트 요약, 활용 절차, 원문 링크를 함께 확인할 수 있습니다. |
| 라이선스 | 코드와 합성 예제의 [MIT](../LICENSE), 자체 작성한 자료의 [CC BY 4.0과 저작자 표시](../LICENSE-CATALOG.md), [외부 원문과의 범위 구분](../LICENSE_SCOPE.md)을 확인합니다. |
| 배포 파일 | [배포 목록](../config/public_release_files.txt)과 [파일별 해시](../release-manifest.json)를 대조합니다. ZIP 내보내기에서는 로컬 모델·수집 설정, 실제 키 파일, 수집 원본, 판정·승인 이력, 로컬 분석 사례를 복사하지 않습니다. |

## 로컬에서 확인하기

설치 안내의 가상환경을 활성화한 뒤 실행합니다. 설치 점검은 합성 예제로 검색 웹과 MCP를 확인합니다. 회귀 테스트는 모의 심사와 파일 입출력을 사용합니다.

```sh
python tools/check_installation.py
python tools/setup_desktop_search.py --check --review-catalog
python -m unittest discover -s tests -v
```

## 공개 범위 확인하기

자체 코드와 합성 예제는 MIT, 카탈로그의 자체 작성 부분은 CC BY 4.0입니다. 연결된 외부 원문과 자료에는 각각 제공자의 권리와 이용 조건이 적용됩니다. [라이선스 적용 범위](../LICENSE_SCOPE.md)

처음 공개할 때는 배포 파일과 커밋 이력을 점검하고, 새 환경에서 웹·MCP 검색과 원문 링크를 확인했습니다. `tools/export_release.py`로 새 후보 ZIP을 만드는 경우에는 별도 검토가 필요하므로 새 ZIP에 `publication_ready: false`가 기록됩니다. 새 배포본을 공유하기 전에 파일과 Git 이력을 함께 확인하세요.
