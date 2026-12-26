"""Evaluation-only treatments using the FinMind live retrieval and answering adapters."""
import asyncio
import hashlib
import json
import re
import uuid
from types import SimpleNamespace

from ..b1_answering.application.service import complete_retrieval
from ..b1_answering.core.policy import Budget, Limits
from ..b1_answering.evidence.grounded import PROMPT_VERSION
from ..b1_answering.providers.evaluation_omniroute import ROUTE, EvaluationOmniRoute
from ..retrieval_orchestration.ai_orchestrator import _collect_bctc_db_bundle
from ..retrieval_orchestration.hybrid_router.decision_engine import ScopeResolver
from ..retrieval_orchestration.live_research import DenseEvidenceRetriever, analyze_live, content_fallback_scope
from ..retrieval_orchestration.web_chat_router import Neo4jChatRetriever

MODES = ('B0', 'B1', 'B2', 'B3')


def scope_for(question, today):
    decision = analyze_live(question, today=today)
    scope = decision['scope']
    if scope.get('source_type') == 'NEWS' and decision['decision'] == 'MARKET_LOOKUP':
        return decision, dict(scope, periods=scope.get('periods') or [None])
    if decision['decision'] == 'SEARCH':
        if scope.get('source_type') == 'BCTC':
            scope = dict(scope, periods=[p + '-YEAR' if re.fullmatch(r'\d{4}', p) else p for p in scope['periods']])
        return decision, scope
    if decision['reason_code'] == 'MULTIPLE_METRICS' and scope.get('companies') and scope.get('periods'):
        return decision, dict(scope, periods=[p + '-YEAR' if re.fullmatch(r'\d{4}', p) else p
                                              for p in scope['periods']])
    return decision, content_fallback_scope(question, decision) if decision['reason_code'] == 'MISSING_METRIC' else None


class HoldoutEvaluation:
    def __init__(self, mode, retriever, graph, provider, limits, pins, *, budget_gate=None):
        self.mode, self.retriever, self.graph = mode, retriever, graph
        self.provider, self.limits, self.pins = provider, limits, pins
        self.budget_gate = budget_gate
        self.resolver = ScopeResolver(reference_date=pins['reference_date'])

    async def check_versions(self):
        corpus = await self.retriever._corpus()
        if (corpus['index_version_id'] != self.pins['index_id']
                or (corpus.get('manifest_sha256') or '').strip() != self.pins['manifest_sha256']):
            raise ValueError('EVALUATION_CORPUS_MISMATCH')
        if self.graph is not None:
            await self.graph.check_pin(self.pins['corpus_id'], self.pins['index_id'])

    def _add_pack(self, items, pack):
        if (pack['corpus_version_id'] != self.pins['corpus_id']
                or pack['data_version'].get('id') != self.pins['index_id']):
            raise ValueError('EVALUATION_CORPUS_MISMATCH')
        for item in pack['items']:
            self._add_item(items, item)

    @staticmethod
    def _add_item(items, item):
        eid = item['evidence_id']
        if eid in items and any(items[eid].get(k) != item.get(k) for k in (
                'source_id', 'source_type', 'chunk_id', 'source_sha256', 'content_sha256', 'locator', 'passage')):
            raise ValueError('EVALUATION_EVIDENCE_CONFLICT')
        items.setdefault(eid, item)

    async def answer(self, question, session_id):
        await self.check_versions()
        today = self.pins['reference_date']
        parts = re.split(r'(?<=[.!?])\s+', question.strip())
        first_decision, first_scope = scope_for(question, today)
        candidates = [(part, scope_for(part, today)[1]) for part in parts] if len(parts) > 1 else [(question, first_scope)]
        lanes = [] if first_decision['decision'] == 'UNSUPPORTED' else candidates
        channels = {}
        steps = []
        items = {}
        scopes = []
        for part, scope in lanes:
            if scope is None:
                continue
            scopes.append(scope)
            structured = self.mode != 'B0' and scope.get('source_type') == 'BCTC'
            if structured and any(not re.fullmatch(r'\d{4}-(?:YEAR|Q[1-4])', p or '') for p in scope['periods']):
                structured = False
            if structured:
                facts, _ = await _collect_bctc_db_bundle(SimpleNamespace(retriever=self.retriever),
                                                         scope['companies'], scope['periods'], 'ALL',
                                                         exact_periods=True)
                steps.append({'channel': 'structured', 'items': len(facts)})
                channels['structured'] = channels.get('structured', 0) + len(facts)
                for item in facts:
                    self._add_item(items, item)
            pack = await self.retriever.retrieve(part, scope)
            steps.append({'channel': 'vector', 'items': len(pack['items'])})
            channels['vector'] = channels.get('vector', 0) + len(pack['items'])
            self._add_pack(items, pack)
            if self.graph is not None:
                resolved = self.resolver.resolve(part)
                if resolved.route_hint in ('GRAPH', 'BOTH') and not resolved.missing_fields:
                    graph_pack, _ = await self.graph.retrieve(resolved.scope)
                    steps.append({'channel': 'graph', 'items': len(graph_pack['items'])})
                    channels['graph'] = channels.get('graph', 0) + len(graph_pack['items'])
                    self._add_pack(items, graph_pack)
        query_id = str(uuid.uuid4())
        result = {'request_id': query_id, 'query_id': query_id, 'execution_mode': 'LIVE',
                  'scope': first_scope or first_decision['scope'], 'errors': [], 'b1_decision': 'SEARCH',
                  'retrieval_backend': f'evaluation-{self.mode}',
                  'evaluation': {'mode': self.mode, 'channels': channels, 'steps': steps}}
        if len({s.get('source_type') for s in scopes}) > 1:
            result['scope'] = {'source_type': 'CONTENT',
                               'companies': sorted({c for s in scopes for c in s.get('companies', [])}),
                               'periods': sorted({p for s in scopes for p in s.get('periods', []) if p})}
        if not items:
            status = 'NO_DATA' if scopes else first_decision['decision']
            return dict(result, status=status, reason_code='NO_DATA' if scopes else first_decision['reason_code'],
                        evidence_pack=None, message='Kho đã khóa chưa có bằng chứng phù hợp.' if scopes else first_decision['message'])
        evidence = list(items.values())[:12]
        result.update(status='EVIDENCE_READY', reason_code='EVIDENCE_READY',
                      evidence_pack={'schema_version': '1.1', 'query_id': query_id,
                                     'corpus_version_id': self.pins['corpus_id'],
                                     'data_version': {'kind': 'INDEX', 'id': self.pins['index_id']},
                                     'items': evidence})
        return await complete_retrieval(question, result, provider=self.provider, limits=self.limits,
                                        budget=Budget(self.limits, daily_budget_gate=self.budget_gate),
                                        b3_enabled=self.mode == 'B3')


def configured(settings):
    return bool(settings.evaluation_corpus_id and settings.evaluation_index_id and settings.evaluation_graph_id
                and settings.evaluation_manifest_sha256 and settings.evaluation_reference_date)


async def build_holdout_evaluation(settings, engine, mode, gold):
    if mode not in MODES or not configured(settings) or engine is None:
        raise ValueError('EVALUATION_PROFILE_UNAVAILABLE')
    pins = {'corpus_id': str(settings.evaluation_corpus_id), 'index_id': str(settings.evaluation_index_id),
            'graph_id': str(settings.evaluation_graph_id), 'manifest_sha256': settings.evaluation_manifest_sha256,
            'reference_date': settings.evaluation_reference_date}
    live_retriever = engine.retriever
    retriever = DenseEvidenceRetriever(live_retriever.pool, live_retriever.embedder, backend='dense',
                                       corpus_version_id=pins['corpus_id'], model_ref=live_retriever.model_ref,
                                       vector_only=True)
    active_graph = engine.hybrid_router.graph_retriever
    graph = Neo4jChatRetriever(retriever, active_graph.reader_factory, active_graph.ticker_map_factory,
                              graph_version_id=pins['graph_id'])
    # Require the same source preflight even before launching the first non-graph arm.
    await asyncio.wait_for(graph.check_pin(pins['corpus_id'], pins['index_id']), 10)
    limits = Limits.load()
    provider = EvaluationOmniRoute(limits, settings.evaluation_omniroute_key.get_secret_value(),
                                   interval=settings.evaluation_request_interval_seconds)
    profile = HoldoutEvaluation(mode, retriever, graph if mode in ('B2', 'B3') else None, provider, limits,
                                pins, budget_gate=engine.daily_budget_gate)
    await asyncio.wait_for(profile.check_versions(), 15)
    digest = hashlib.sha256(json.dumps(gold, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
    return profile, {'dataset': 'h80', 'mode': mode, 'dataset_sha256': digest, 'model': ROUTE,
                     'prompt': PROMPT_VERSION, **dict(pins, reference_date=pins['reference_date'].isoformat())}
