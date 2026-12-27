"""Separate hybrid trial entry point; reuse the ten standard desktop tools."""
import os
from functools import partial

os.environ['FASTMCP_CHECK_FOR_UPDATES'] = 'off'

import desktop_mcp as desktop
from analysis_cases import AnalysisCaseStore
from desktop_trial_search import TrialLibrary, TRIAL_INSTRUCTIONS
from trial_research import TrialResearchFlow

TRIAL_ANSWER_INSTRUCTIONS = desktop.DESKTOP_ANSWER_INSTRUCTIONS + TRIAL_INSTRUCTIONS
if len(TRIAL_ANSWER_INSTRUCTIONS) > 4096:
    raise ValueError('trial workflow instructions exceed the desktop instruction limit')

desktop.library = TrialLibrary(desktop.library)
desktop.case_store = AnalysisCaseStore(os.environ.get('ANALYSIS_RECIPE_CASES_DIR'), desktop.library)
review_search = partial(desktop.library.search_with_candidate_review, rank_by_evidence=True, refine_intent=True)
desktop.flow = TrialResearchFlow(search=review_search, web=desktop.deny_web, require_answer_check=True)
# Existing prompt/render functions resolve this global at call time.
desktop.DESKTOP_ANSWER_INSTRUCTIONS = TRIAL_ANSWER_INSTRUCTIONS
mcp = desktop.mcp
mcp.instructions = TRIAL_ANSWER_INSTRUCTIONS


@mcp.tool(annotations=desktop.READ)
def compare_library_search(question: str, question_types: list[str] | None = None, limit: int = 5) -> dict:
    """같은 질문으로 원래 BM25, 기존 하이브리드, 현재 추가 검토 후보를 비교한다.

    공개 주제어를 사용한다. 질문은 로컬 메모리·CPU 자식 프로세스 파이프에만 전달하며 저장/외부 검색하지 않는다.
    후보의 관련성·충분성은 별도 판단한다. 이 비교는 begin→review→render→check 흐름을 대신하지 않는다.
    부분 검증 관점·적용 용어·자료 부재·한계를 확인한다. 모델/색인 오류를 빈 검색으로 처리하지 않는다.
    """
    return desktop.library.compare_candidate_review(
        question, question_types, limit, rank_by_evidence=True, refine_intent=True)


if __name__ == '__main__':
    mcp.run(transport='stdio')
