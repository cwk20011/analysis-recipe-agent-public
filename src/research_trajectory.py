"""Bounded procedure events with fixed reason codes and no free-form text."""
from copy import deepcopy
from functools import wraps
from inspect import iscoroutinefunction
import re

from partial_research import KINDS


SEARCH_DISPOSITIONS = {
    'weak_evidence': ('withheld', 'weak_evidence'),
    'below_threshold': ('withheld', 'below_similarity_threshold'),
    'without_price_renewal_evidence': ('excluded', 'price_renewal_relationship_missing'),
    'direct_without_price_renewal_evidence': ('excluded', 'price_renewal_relationship_missing'),
    'outside_practical_purpose': ('excluded', 'practical_purpose_mismatch'),
    'allocation_constraint_mismatch': ('excluded', 'explicit_method_or_type_mismatch'),
}


def disposition_rows(groups):
    return [{'status': status, 'reason_code': code, 'count': len(ids),
             'public_ids': sorted(rid for rid in ids if re.fullmatch(r'[0-9a-f]{12}', rid))[:6]}
            for (status, code), ids in sorted(groups.items()) if ids]


def candidate_diagnostics(session, result):
    search = session['search']
    partial = session['partial']
    groups = {}
    for field, key in SEARCH_DISPOSITIONS.items():
        for rows in search.get('candidate_review', {}).get(field, {}).values():
            for row in rows:
                groups.setdefault(key, set()).add(row['id'] if isinstance(row, dict) else row)
    for code, ids in partial.get('trace_exclusions', {}).items():
        groups.setdefault(('excluded', code), set()).update(ids)
    if session.get('source_design_exclusions'):
        groups.setdefault(('excluded', 'source_design_evidence_missing'), set()).update(
            session['source_design_exclusions'])
    if session.get('root_method_exclusions'):
        groups.setdefault(('excluded', 'explicit_method_or_type_mismatch'), set()).update(session['root_method_exclusions'])
    if session.get('suppressed_reviewed_ids'):
        groups.setdefault(('excluded', 'previously_reviewed_excluded'), set()).update(session['suppressed_reviewed_ids'])
    aspects = partial.get('trace_aspects')
    if aspects is None:
        aspects = [{'aspect': 'subquery_' + str(index), 'status': subquery['status'],
                    'shown': {kind: sum(subquery['query'] in row['matched_queries']
                                        for row in partial['candidates'][kind]) for kind in KINDS}}
                   for index, subquery in enumerate(partial['searches'], 1)]
    selected = {row['id'] for row in result.get('library', [])}
    reviewed = {}
    for row in result.get('partial_review', {}).get('assessments', []):
        if not row['relevant']:
            reviewed.setdefault(('excluded', row.get('reason_code', 'reviewer_excluded')), set()).add(row['id'])
    diagnostics = {'aspects': deepcopy(aspects),
                   'direct_candidates': {kind: len(search['sources'][kind].get('data', {}).get('results', [])) for kind in KINDS},
                   'search_dispositions': disposition_rows(groups),
                   'review_dispositions': disposition_rows(reviewed)}
    if session.get('source_design') is not None:
        diagnostics['source_design'] = session['source_design']
    if 'library' in result:
        diagnostics['direct_not_selected'] = {
            kind: sum(row['id'] not in selected for row in search['sources'][kind]['data']['results'])
            for kind in KINDS}
    return diagnostics


def traced(action):
    def decorate(fn):
        def record(self, args, kwargs, result=None, error=False):
            token = (result or {}).get('search_id') if action == 'begin' else (args[0] if args else kwargs.get('token'))
            if action == 'begin' and error:
                token = kwargs.get('previous_search_id', args[4] if len(args) > 4 else None)
            with self.lock:
                session = self.sessions.get(token)
                if session is None:
                    return
                events = session.setdefault('events', [])
                sequence = session.get('event_sequence', 0) + 1
                session['event_sequence'] = sequence
                row = {'sequence': sequence, 'action': action, 'status': 'error' if error else 'ok'}
                if not error:
                    row['next_step'] = result.get('next_step', '')
                    if action == 'review':
                        row['web_status'] = result['web']['status'] if 'web' in result else 'not_requested'
                        if result.get('retry_status') == 'no_new_evidence':
                            row['retry_status'] = 'no_new_evidence'
                    row['partial_candidates'] = sum(len(v) for v in result.get('partial_research', {}).get('candidates', {}).values())
                    row['selected_sources'] = len(result.get('library', result.get('sources', [])))
                    if action in {'begin', 'review'}:
                        row['retrieval'] = candidate_diagnostics(session, result)
                events.append(row)
                del events[:-32]
                if result is not None:
                    result['trajectory'] = {'flow_id': token, 'events': deepcopy(events),
                        'previous_flow_id': session.get('previous_search_id'),
                        'earlier_events_omitted': sequence > len(events),
                        'scope': 'server_tool_execution_only', 'client_final_observed': False,
                        'storage': 'bounded_session_memory_no_text'}
        if iscoroutinefunction(fn):
            @wraps(fn)
            async def async_call(self, *args, **kwargs):
                try:
                    value = await fn(self, *args, **kwargs)
                except Exception:
                    record(self, args, kwargs, error=True)
                    raise
                record(self, args, kwargs, value)
                return value
            return async_call
        @wraps(fn)
        def call(self, *args, **kwargs):
            try:
                value = fn(self, *args, **kwargs)
            except Exception:
                record(self, args, kwargs, error=True)
                raise
            record(self, args, kwargs, value)
            return value
        return call
    return decorate
