"""Expose the web chat's corpus-verified personnel evidence through the hybrid API."""
import asyncio
from concurrent.futures import TimeoutError as FutureTimeout

from .adapters import AdapterResult
from .decision_engine import SessionScope

PERSONNEL = {'HOLDS_ROLE','APPOINTS','DISMISSES','FORMER_ROLE','RESIGNS','REQUESTS_RESIGNATION'}


class VerifiedPersonnelAdapter:
    def __init__(self, fallback, retrieve, event_loop, *, timeout=60):
        self.fallback, self.retrieve, self.loop, self.timeout = fallback, retrieve, event_loop, timeout
        self.calls = fallback.calls

    @staticmethod
    def preserves_source_periods(task):
        params=task.params
        return (task.adapter=='GRAPH' and task.operation in ('find_relationships','find_people_by_role')
                and bool(params.get('position_code') or params.get('person_name') or set(params.get('relation_types') or ()) & PERSONNEL))

    def execute(self, task, *, dependency=None):
        params=task.params
        types=set(params.get('relation_types') or ())
        personnel=self.preserves_source_periods(task)
        if not personnel:
            return self.fallback.execute(task,dependency=dependency)
        self.calls.append({'task_id':task.id,'operation':task.operation})
        scope=SessionScope(companies=tuple(params.get('companies') or ()),
            periods=tuple(params.get('periods') or ('LATEST_AVAILABLE_PERIOD',)),
            person_name=params.get('person_name'),position_code=params.get('position_code'),
            event_type=params.get('event_type'),relation_types=tuple(types or ('HOLDS_ROLE',)))
        future=asyncio.run_coroutine_threadsafe(self.retrieve(scope),self.loop)
        try:
            pack,facts= future.result(timeout=self.timeout)
        except FutureTimeout:
            future.cancel()
            return AdapterResult(task.id,'GRAPH','SYSTEM_UNAVAILABLE','GRAPH_SOURCE_TIMEOUT',provenance='LIVE/GRAPH')
        except Exception:
            return AdapterResult(task.id,'GRAPH','SYSTEM_UNAVAILABLE','GRAPH_SOURCE_REPLAY_FAILED',provenance='LIVE/GRAPH')
        if not facts:
            return AdapterResult(task.id,'GRAPH','NO_DATA','GRAPH_NO_RELATIONS',provenance='LIVE/GRAPH')
        evidence=tuple(dict(source_id=i['chunk_id'],document_id=i['source_id'],chunk_id=i['chunk_id'],
            locator=i['locator'],quote=i['passage'],source_sha256=i['source_sha256'],
            content_hash=i['content_sha256'],source_verified=True,label='LIVE/GRAPH',
            corpus_id=pack['corpus_version_id'],index_version_id=pack['data_version']['id']) for i in pack['items'])
        if not evidence or any(not i['source_verified'] for i in pack['items']):
            return AdapterResult(task.id,'GRAPH','SYSTEM_UNAVAILABLE','GRAPH_EVIDENCE_MISSING',provenance='LIVE/GRAPH')
        paths=tuple(dict(graph_version_id=f['graph_version_id'],relations=[dict(
            relation_id=f['relation_id'],relation_type=f['relation_type'],subject_name=f['subject'],
            object_name=f['object'],attributes=dict(position=f.get('position'),
                source_report_year=f.get('source_report_year'),time_scope='SOURCE_DOCUMENT_NOT_CURRENT_OFFICE'),
            evidence_ids=f['evidence_ids'])]) for f in facts)
        return AdapterResult(task.id,'GRAPH','OK','GRAPH_RELATIONS_OK',evidence=evidence,data=paths,provenance='LIVE/GRAPH')
