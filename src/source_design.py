"""Evidence policy for source study-design constraints, independent of search text."""
from copy import deepcopy
from typing import Literal
import re

from search_constraints import fields_for_record, named_method_match

SourceDesign = Literal['randomized_experiment']
RANDOMIZED_EXPERIMENT = 'randomized_experiment'

RANDOMIZED_DESIGN = (
    r'(?<!non-)(?<!non )(?<!not )\brandomi[sz]ed[ -]+(?:controlled[ -]+)?(?:experiments?|trials?|stud(?:y|ies))\b'
    r'|\bRCTs?\b|\brandom(?:ly|i[sz]ed)?\s+(?:assign\w*|allocat\w*|buckets?)\b'
    r'|\b(?:participants|users|subjects|units|cohorts|groups)\s+(?:were\s+)?'
    r'(?:randomi[sz]ed|randomly\s+(?:assigned|allocated))\b'
    r'|(?<!비)(?<!비 )무작위\s*(?:(?:배정|대조|비교)\s*){0,2}(?:실험|시험|연구)'
    r'|(?<!비)(?<!비 )무작위\s*(?:배정|할당)')
SOURCE_NOUN = r'(?:case stud(?:y|ies)|cases?|stud(?:y|ies)|examples?|papers?|sources?|evidence|reports?)'
SOURCE_MODIFIER = r'(?:(?:a|an|the|actual|real(?:-world)?|documented|verified|explicit|published|peer[ -]reviewed)\s+)*'
SOURCE_LINK = r'(?:of|from|on|using|based on|with|in which|that (?:use[ds]?|employ(?:ed|s)?|report(?:ed|s)?))'
QUALIFIED_SOURCE_DESIGN = rf'(?:{SOURCE_MODIFIER}{SOURCE_NOUN}\s+{SOURCE_LINK}\s+)?{SOURCE_MODIFIER}(?:{RANDOMIZED_DESIGN})'
RANDOMIZED_SOURCE_REQUEST = re.compile(
    # Direct object of a request, an explicit source constraint, or the source's design.
    rf'\b(?:find|show|cite|share|give|list|need|want|look(?:ing)? for|pull|retrieve)\b'
    rf'\s+(?:(?:me|us|some|only)\s+)*{QUALIFIED_SOURCE_DESIGN}'
    rf'|\b{SOURCE_NOUN}\b\s+(?:(?:must|should)\s+(?:be|use|include)\s+|'
    rf'(?:that|where|in which|which)\s+(?:(?:use[ds]?|employ(?:ed|s)?)\s+)?)'
    rf'{SOURCE_MODIFIER}(?:{RANDOMIZED_DESIGN})'
    rf'|\b(?:require|only|(?:restrict|limit|confine|filter)\s+(?:(?:the|your)\s+)?'
    rf'(?:results|sources|evidence|citations)\s+(?:only\s+)?to)\s+{QUALIFIED_SOURCE_DESIGN}'
    rf'|(?:{RANDOMIZED_DESIGN})\s+(?:only\b|{SOURCE_NOUN}\b)'
    rf'|(?:{RANDOMIZED_DESIGN})[^.!?;,\n]{{0,36}}?'
    r'(?:사례|논문|연구|자료)\s*(?:만|를|을|가|로|에\s*한정|좀|찾|보여|추천|있(?:나|을까))'
    rf'|(?:사례|논문|연구|자료)(?:는|에서|\s*중)\s*(?:(?:반드시|실제(?:로)?|명시적으로)\s*)*(?:{RANDOMIZED_DESIGN})',
    re.I,
)
RANDOMIZED_DESIGN_EVIDENCE = re.compile(
    rf'{RANDOMIZED_DESIGN}|\b(?:assign\w*|allocat\w*|split)\b[^.!?\n]{{0,65}}\bat random\b'
    r'|\bwere\s+randomi[sz]ed\b', re.I)
NON_RANDOMIZED_CONTEXT = re.compile(
    r'비\s*무작위|무작위.{0,15}(?:아니|않|없|못)|\b(?:non[- ]|not\s+|without\s+)random'
    r'|\b(?:did not|never|recommend|propose|could|would|should|plan to)\b[^.!?\n]{0,35}\brandom', re.I)


def randomized_source_requested(question):
    return bool(RANDOMIZED_SOURCE_REQUEST.search(question))


def randomized_source_supported(record):
    if record.get('data_origin') == 'synthetic_demo':
        return False
    for field, text in fields_for_record(record):
        if field in {'case_summary', 'approach', 'evidence'}:
            for passage in re.split(r'(?<!\d)\.|\.(?!\d)|[!?。！？;\n]', text):
                if not NON_RANDOMIZED_CONTEXT.search(passage) and RANDOMIZED_DESIGN_EVIDENCE.search(passage):
                    return True
    return False


def infer_source_design(question):
    return RANDOMIZED_EXPERIMENT if randomized_source_requested(question) else None


def filter_source_design(result, design, excluded_ids, *, root_question=None, root_types=None, method_exclusions=None):
    """Keep design, named method and type restrictions out of rewritten query text."""
    if design is None and root_question is None:
        return result

    def verified(rows):
        kept = []
        for row in rows:
            if design is not None and not randomized_source_supported(row):
                excluded_ids.add(row['id'])
            elif root_question is not None and not named_method_match(row, root_question, root_types):
                if method_exclusions is not None:
                    method_exclusions.add(row['id'])
            else:
                kept.append(row)
        return kept

    result = deepcopy(result)
    for source in result.get('sources', {}).values():
        data = source.get('data', {})
        if 'results' in data:
            data['results'] = verified(data['results'])
    for field in ('additional_review_candidates', 'aspect_review_candidates'):
        if field in result:
            result[field] = {kind: verified(rows) for kind, rows in result[field].items()}
    review = result.get('candidate_review', {})
    if design is not None and 'weak_evidence' in review:
        # These previews don't contain enough evidence to verify a study design.
        review['weak_evidence'] = {kind: [] for kind in review['weak_evidence']}
    return result
