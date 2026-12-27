"""Shared checks for explicit retrieval constraints and indexed fields."""
import re


_DEMAND = re.compile(
    r'수요|(?:예약|주문|판매|운행)\s*(?:총량|량|건수|수치|수(?!요|익))|이용량|'
    r'\b(?:demand|(?:booking|order|sales|ride|traffic)\s+(?:volume|counts?|totals?))\b', re.I)
_FORECAST = re.compile(r'예측|\bforecast\w*\b', re.I)
_FORECAST_CHANGE = re.compile(
    r'재학습|재적합|구조\s*(?:적(?:으로)?\s*)?(?:변화|변경|전환|바뀌|바뀐)|'
    r'분포\s*(?:이동|변화)|\b(?:retrain\w*|refit\w*|(?:structural|regime|distribution)\s+'
    r'(?:breaks?|changes?|shifts?)|concept drift)\b', re.I)
_PROXY_METRIC = re.compile(
    r'대리\s*(?:지표|변수|결과)|선행\s*지표|\b(?:surroga\w*|(?:proxy|leading)\s+(?:metrics?|indicators?|outcomes?))\b', re.I)
_EARLY_MEASURE = re.compile(
    r'(?:단기|초기).{0,20}(?:지표|반응|신호)|\b(?:early|short[ -]term)\s+\w*\s*'
    r'(?:signals?|metrics?|outcomes?|measures?|responses?)\b', re.I)
_LATER_OUTCOME = re.compile(
    r'(?:장기|중장기).{0,12}(?:효과|성과|결과|주문|구매|유지율|매출|재방문)|'
    r'\b(?:long[ -]term|long[ -]run|later|delayed)\s+(?:effects?|outcomes?|impacts?|'
    r'retention|sales|orders?|revenue|purchases?)\b', re.I)
_OUTCOME_LINK = re.compile(
    r'추정|예측|대변|대신|매개|검증|대조|연관|\b(?:estimat\w*|predict\w*|validat\w*|'
    r'represent\w*|mediat\w*|correlat\w*|proxy for|surrogate for)\b', re.I)
_NEGATED_COVERAGE = re.compile(r'다루지\s*않|검증하지\s*않|제시하지\s*않|\b(?:did not|does not) (?:test|validate|address)\b', re.I)


def fields_for_record(record):
    recipe=record.get('recipe') or {}
    fields=[('title',record.get('title')),('case_summary',record.get('case_summary') or record.get('summary')),
        *[('approach',v) for v in record.get('approach',[])],
        *[('evidence',v.get('claim')) for v in record.get('evidence',[])],
        ('when_to_use',recipe.get('when_to_use')),
        *[('keywords',v) for v in record.get('keywords',[])],
        *[('validation',v) for v in recipe.get('validation',[])],
        *[('cautions',v) for v in (recipe.get('outputs_and_cautions') or {}).get('cautions',[])],
        ('limitations',record.get('limitations'))]
    return [(key,re.sub(r'\s+',' ',value).strip()) for key,value in fields if isinstance(value,str) and value.strip()]


def aspect_evidence_exclusion(record, query):
    """Check reported evidence for narrow requests that can match incidental vocabulary."""
    forecast_change = all(pattern.search(query) for pattern in (_DEMAND, _FORECAST, _FORECAST_CHANGE))
    surrogate_outcome = _LATER_OUTCOME.search(query) and (
        _PROXY_METRIC.search(query) or (_EARLY_MEASURE.search(query) and _OUTCOME_LINK.search(query)))
    if not forecast_change and not surrogate_outcome:
        return None
    passages = [passage for field, text in fields_for_record(record)
                if field in {'case_summary', 'approach', 'evidence'}
                for passage in re.split(r'(?<!\d)[.!?。！？;]|\.(?!\d)', text)
                if not _NEGATED_COVERAGE.search(passage)]
    if forecast_change:
        forecast_passages = [passage for passage in passages if _FORECAST.search(passage)]
        if not (any(_DEMAND.search(passage) for passage in forecast_passages) and
                any(_FORECAST_CHANGE.search(passage) for passage in forecast_passages)):
            return 'forecast_target_or_change_evidence_missing'
    if surrogate_outcome and not any(_LATER_OUTCOME.search(passage) and _OUTCOME_LINK.search(passage) and
            (_PROXY_METRIC.search(passage) or _EARLY_MEASURE.search(passage)) for passage in passages):
        return 'surrogate_outcome_link_missing'
    return None


def named_method_match(record,question,question_types=None):
    codes=question_types or re.findall(r'\b[AD]\d{2}\b',question,re.I)
    if codes and not {c.upper() for c in codes}.intersection(record.get('question_types',[])):return False
    # Check named methods in primary curated content, not an incidental caution/limitation.
    primary=' '.join(v for k,v in fields_for_record(record) if k not in ('validation','cautions','limitations')).casefold()
    methods=[(r'(?<![a-z0-9])'+name+r'(?![a-z0-9])',r'(?<![a-z0-9])'+name+r'(?![a-z0-9])')
        for name in ('cupac','cuped','aipw','anova',r't[ -]?test')]+[
        (r'이중차분|differences?[ -]+in[ -]+differences',r'이중차분|차분의?\s*차분|differences?[ -]+in[ -]+differences'),
        (r'회귀불연속|regression discontinuity',r'회귀불연속|regression discontinuity'),
        (r'cohen.?s?\s*kappa|코헨.*카파',r'cohen.?s?\s*kappa|코헨.*카파')]
    return all(not re.search(q,question,re.I) or re.search(p,primary,re.I) for q,p in methods)


def explicit_match(record,question,question_types=None):
    if not named_method_match(record,question,question_types):return False
    primary=' '.join(v for k,v in fields_for_record(record) if k not in ('validation','cautions','limitations')).casefold()
    random=r'무작위\s*(?:(?:배정|대조|비교)\s*){0,2}실험|randomi[sz]ed[ -]+(?:controlled[ -]+)?(?:experiment|trial)'
    if re.search(random,question,re.I) and not re.search(r'무작위|randomi[sz]',primary,re.I):return False
    return True
