"""회사 Claude용 스냅샷 검색·답변 검사·선택한 사내 DB. 외부 웹은 금지한다."""
import os
from typing import Annotated
from fastmcp import FastMCP
from pydantic import Field
from desktop_search import DesktopLibrary, REVIEW_CATALOG_ENV
from research_flow import ResearchFlow, SEARCH_INSTRUCTIONS
from recipe_adaptation import ADAPTATION_INSTRUCTIONS, with_adaptation_guidance
from desktop_answer_guard import DESKTOP_ANSWER_INSTRUCTIONS
from analysis_cases import AnalysisCaseStore
from aspect_retry import RetryAspect
from source_design import SourceDesign

library = DesktopLibrary(review_catalog=os.environ.get(REVIEW_CATALOG_ENV) == '1')
case_store = AnalysisCaseStore(os.environ.get('ANALYSIS_RECIPE_CASES_DIR'), library)


async def deny_web(query):
    raise RuntimeError('이 프로필은 외부 웹 검색을 실행하지 않습니다.')


flow = ResearchFlow(search=library.search, web=deny_web, require_answer_check=True)
mcp = FastMCP(name='analysis-recipe-desktop', instructions=DESKTOP_ANSWER_INSTRUCTIONS)
READ = {'readOnlyHint': True, 'openWorldHint': False}
WRITE = {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}


@mcp.tool(annotations=READ)
def begin_library_research(question: str, question_types: list[str] | None = None, limit: int = 5,
                           allow_web: Annotated[bool, Field(strict=True)] = False,
                           previous_search_id: str | None = None,
                           retry_aspects: list[RetryAspect] | None = None,
                           source_design: SourceDesign | None = None,
                           search_query: str | None = None) -> dict:
    """분석 계획·SQL 설계 전에 참고할 접근·검증 관점을 찾는다. 레시피 요청이 없어도 사용한다.

    question에는 사내 정보를 빼고 일반화한 요청·명시 조건을 보존한다. 짧은 검색어는 별도 search_query에 넣는다.
    자료 자체가 무작위 실험이어야 할 때 source_design='randomized_experiment'를 전달한다.
    현재 실험의 설명일 때는 생략한다. 출처 조건은 연결 재검색에도 유지된다.
    후보 조회는 이번 분석의 실행·검증 결과가 아니다. allow_web 요청 값과 무관하게 외부 웹을 금지한다.
    부족 판단 뒤 재검색은 previous_search_id로 이전 검토를 연결한다. next_step을 따르며 최대 2회다.
    재검색 관점은 현재 자료가 답하지 못하고 분석 설계나 결론이 달라질 1~3개만 고른다.
    첫 question을 유지한 채 retry_aspects의 각 항목에 gap, 공개 query, 판단이 달라지는 이유 why를 채운다.
    첫 질문의 명시 방법·유형·조건은 유지하고 회사명·수치·내부 정보는 어느 필드에도 넣지 않는다.
    """
    result = flow.begin(question, question_types, limit, allow_web=False, previous_search_id=previous_search_id,
                        retry_aspects=retry_aspects, source_design=source_design, search_query=search_query)
    result['policy'] = '저장 자료 전용: 외부 웹 검색 금지'
    return result


@mcp.tool(annotations=READ)
async def review_library_research(search_id: str, recipe_ids: list[str], reference_ids: list[str],
                                  sufficient: bool, reason: str, partial_reviews: list[dict] | None = None) -> dict:
    """두 자료 종류의 ID·충분성을 판단한다. partial_research 모든 후보에 partial_reviews를 전달한다.

    새 부분 후보의 id, relevant(boolean), reason을 적는다. 관련 후보는 contribution(활용 관점)과 not_covered(미충족 범위)를 적으면 자동 선택된다.
    recipe_ids·reference_ids에는 새로 선택하는 직접 후보를 보낸다. 연결 재검색의 이전 선택과 부분 검토는 서버가 이어받는다.
    무관 후보는 이유와 함께 제외한다. 부분 자료만으로 질문 전체를 해결했다고 하지 않는다. 외부 웹 검색은 하지 않는다.
    """
    return await flow.review(search_id, recipe_ids, reference_ids, sufficient, reason,partial_reviews=partial_reviews)


@mcp.tool(annotations=READ)
def render_research_answer(search_id: str, answer: str, source_ids: list[str]) -> dict:
    """원문 사실과 이번 적용 제안·실행 여부를 구분해 출처를 생성한다. 재작성한 최종 문장은 다음 검사 도구에 전달한다."""
    result = flow.render(search_id, answer, source_ids)
    result['next_step'] = 'check_research_answer'
    result['final_answer_guidance'] = DESKTOP_ANSWER_INSTRUCTIONS
    return result


@mcp.tool(annotations=READ)
def check_research_answer(search_id: str, answer: str, render_contract_digest: str) -> dict:
    """재작성한 최종 문장을 최신 렌더 계약과 대조하고 범위·한계·출처 누락을 복구한다.

    render_contract_digest는 render_research_answer.provenance_contract.digest다.
    반환된 markdown을 그대로 응답하고 이후 고치면 다시 검사한다. 이 검사는 제출 문장에만 유효하며
    Claude가 실제 보낸 답변이나 각 주장의 사실성을 확인하지 않는다. 회사 파일을 읽거나 문장을 저장하지 않는다.
    """
    return flow.check_answer(search_id, answer, render_contract_digest)


@mcp.prompt(name='analysis_recipe_workflow')
def analysis_recipe_workflow() -> str:
    """레시피 검색·부분 자료 검토·최종 답변 검사 지침. 미지원 앱은 동봉한 프로젝트 지침을 사용한다."""
    return DESKTOP_ANSWER_INSTRUCTIONS


@mcp.tool(annotations=READ)
def get_library_item(item_id: str, include_analysis_cases: Annotated[bool, Field(strict=True)] = False) -> dict:
    """전체 내용·한계·유형·원문·적용 지침을 조회한다. 현재 질문과의 차이를 따져 선택·변경한다."""
    record = library.get_item(item_id)
    if not record: return {'error': '해당 자료를 찾지 못했습니다.'}
    result = with_adaptation_guidance(record)
    if include_analysis_cases:
        result['related_analysis_cases'] = case_store.search(recipe_id=item_id)
    return result


@mcp.tool(annotations=READ)
def list_question_types() -> list[dict]:
    """질문 유형 설명과 현재 묶음의 자료 종류별 건수를 조회한다."""
    return library.list_types()


@mcp.tool(annotations=READ)
def get_library_info() -> dict:
    """자료 스냅샷 생성 시각·건수·해시·웹 금지 정책을 확인한다. 실시간 동기화가 아니다."""
    return {**library.info, 'analysis_cases': case_store.info}


@mcp.tool(annotations=WRITE)
def save_analysis_case(case: dict, recipe_ids: list[str] | None, request_id: str,
                       case_id: str | None = None, expected_revision: int | None = None) -> dict:
    """요청받은 분석 요약을 지정한 사내 로컬 DB에 저장한다. 원시 데이터·비밀값은 보내지 않는다.

    새 사례는 title/question과 승인 recipe_ids가 필요하다. 조건/적용 변경/한계/교훈은 문자열 목록,
    analysis_artifacts는 label/location/version 객체 목록이다. 산출물 파일은 열지 않는다.
    validation_checks는 check/result(not_run,passed,failed,inconclusive)/evidence_ref/reviewer/reviewed_at/note 목록이다.
    기본 상태는 planned. reviewed는 근거 위치·검토자·ISO시각이 있는 자기 보고이며 실제 검증 인증이 아니다.
    request_id는 요청별 영문숫자_- 8~80자이며 같은 요청 재전송에는 그대로 쓴다.
    수정은 case_id와 현재 expected_revision이 필요하다. recipe_ids=null이면 기존 자료 버전을 유지한다.
    전체 판본 교체이므로 먼저 get_analysis_case로 읽고 case의 recipe_links를 제외한 모든 기존 항목을 유지·수정해 전달한다.
    비어 있지 않은 기존 필드를 생략하면 거부한다. 의도적인 삭제는 빈 목록/빈 값으로 명시한다.
    recipe_links/카탈로그 해시는 서버가 채운다. 새 내용으로 같은 request_id를 재사용하지 않는다.
    """
    return case_store.save(case, recipe_ids, request_id, case_id=case_id, expected_revision=expected_revision)


@mcp.tool(annotations=READ)
def get_analysis_case(case_id: str, revision: int | None = None) -> dict:
    """사내 분석의 요약·참고 자료 판본·검증 보고·수정 이력을 조회한다. revision 생략 시 최신판."""
    return case_store.get(case_id, revision)


@mcp.tool(annotations=READ)
def search_analysis_cases(query: str = '', recipe_id: str | None = None,
                          status: str | None = None, limit: int = 5) -> dict:
    """사내 DB에서만 FTS5 BM25·접두어 검색한다. 핵심어를 공백으로 구분한다. 외부 API·웹 전환 없음.

    recipe_id는 과거 판본의 연결도 찾으며 matched_recipe_revisions를 반환한다.
    최신 조건·교훈·검증 질문/메모와 당시 참고 제목도 검색한다. 빈 query는 최근 사례/필터 조회다.
    검색은 후보 목록이다. 활용 전 get_analysis_case로 조건·검증·한계·출처를 읽는다.
    과거 연결은 matched_recipe_revisions의 판본으로 조회한다. 계획·실행·검토 상태를 구분한다.
    """
    return case_store.search(query, recipe_id=recipe_id, status=status, limit=limit)


if __name__ == '__main__':
    mcp.run(transport='stdio')
