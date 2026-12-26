"""Bridge the authenticated web chat to the shared router and read-only graph.

Vector-only turns keep the existing financial/market pipeline. GRAPH/BOTH never
fall back to unrelated NEWS when Neo4j or its source replay is unavailable.
"""
import asyncio
import copy
import json
import re
import uuid
import unicodedata

from ..core.usage_tracking import stage
from .hybrid_router.decision_engine import SessionScope, ScopeResolver, position_matches, _normalize
from .hybrid_router.adapters import _period_window
from ..b1_answering.application.service import complete_retrieval
from ..b1_answering.evidence.citations import CitationError, prepare_evidence
from ..documents.chunk_reconstruction import ReconstructionError
from ..graph.viewer import SOURCE_SCOPE
from ..graph_review.models import Evidence, SourceProblem
from ..graph_review.sources import PostgresSourceReader, compare_source


class GraphChatError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def session_scope(context):
    values = (context or {}).get('_hybrid_context') or context or {}
    return SessionScope(**{key: values[key] for key in SessionScope.__dataclass_fields__
                           if key in values})


def anchor_graph_time(answer):
    """Resolve source-relative wording against the document, never today's date.

    Support quotes stay verbatim. Only presentation/claim wording is qualified;
    no date of departure, current-office assertion or new date is introduced.
    """
    if answer.get('status') != 'DRAFT_READY':
        return
    def anchored(text):
        text = re.sub(r'\b(?:tới|đến)\s+nay\b', 'đến thời điểm tài liệu ghi nhận', text, flags=re.I)
        return re.sub(r'\bhiện\s+(?:nay|tại)\b', 'tại thời điểm tài liệu ghi nhận', text, flags=re.I)
    before = answer['draft']
    answer['draft'] = anchored(before)
    for claim in answer.get('claims') or []:
        claim['text'] = anchored(claim['text'])
    if answer['draft'] != before:
        answer.setdefault('trace', []).append(dict(event='graph_source_relative_time_anchored'))


# The graph's recorded source can no longer be matched in the serving corpus: the relation is stale, not wrong.
# A quote that no longer matches its source (GRAPH_SOURCE_MISMATCH) stays a hard failure: that is not staleness.
STALE_SOURCE_CODES = frozenset({'GRAPH_SOURCE_NOT_IN_ACTIVE_CORPUS', 'GRAPH_SOURCE_VERSION_MISMATCH'})


RELATION_LABELS = {'HAS_SUBSIDIARY': 'có công ty con', 'HAS_ASSOCIATE': 'có công ty liên kết',
                   'HOLDS_ROLE': '- chức vụ theo tài liệu', 'INVOLVES': 'liên quan đến sự kiện'}
MAX_EXTRACT_LINES = 30
MAX_EVENT_RELATIONS = 15


def citation_source_type(doc_type, locator):
    # Permanent storage does not change the original verified source contract.
    if doc_type == 'REFERENCE_SOURCE':
        doc_type = locator.get('doc_type')
    return {'ANNUAL_REPORT': 'BCTN', 'NEWS': 'NEWS',
            'FINANCIAL_STATEMENT': 'BCTC'}.get(doc_type, doc_type)


def graph_relations_extract(facts, pack, relation_types):
    """Answer from the verified graph relations themselves when the model's wording could not be verified.

    Each listed name must appear verbatim in the cited source; one that does not is left out, and nothing
    is listed when no relation survives. Only the relation types the question asked for are used.
    Returns the fields to merge into `answering`, or None.
    """
    wanted = [t for t in (relation_types or []) if t in RELATION_LABELS]
    if not wanted or not facts:
        return None
    evidence = {i['evidence_id']: i for i in pack.get('items') or []}
    squash = lambda text: ' '.join(unicodedata.normalize('NFC', str(text)).casefold().split())
    groups, seen, numbers, citations = {}, set(), {}, []
    for fact in facts:
        if fact.get('relation_type') not in wanted:
            continue
        role = fact['relation_type'] == 'HOLDS_ROLE'
        event_rel = fact['relation_type'] == 'INVOLVES'
        if role and not fact.get('position'):
            continue
        key = (fact['relation_type'], fact['subject'], fact['object'], fact.get('position') if role else None)
        if key in seen:
            continue             # the same pair reported in several annual reports
        # For a role the person is the listed name; for an event relation the event title is subject;
        # for a company relation the related company is object.
        name = fact['subject'] if (role or event_rel) else fact['object']
        source = next((evidence[e] for e in fact.get('evidence_ids') or []
                       if e in evidence and (
                           squash(name) in squash(evidence[e]['passage'])
                           or (event_rel and squash(fact['object']) in squash(evidence[e]['passage']))
                       )), None)
        if source is None:
            continue
        seen.add(key)
        if source['evidence_id'] not in numbers:
            numbers[source['evidence_id']] = len(numbers) + 1
            citations.append({**{k: copy.deepcopy(source[k]) for k in (
                'evidence_id', 'source_id', 'chunk_id', 'source_sha256', 'locator', 'content_sha256',
                'source_verified', 'title', 'source_type', 'source_url') if k in source}, 'citation_number': numbers[source['evidence_id']]})
        if role:
            groups.setdefault((fact['relation_type'], fact['object']), []).append(
                (f"{fact['subject']} ({fact['position']})", source['evidence_id']))
        elif event_rel:
            groups.setdefault((fact['relation_type'], fact['object']), []).append((fact['subject'], source['evidence_id']))
        else:
            groups.setdefault((fact['relation_type'], fact['subject']), []).append((fact['object'], source['evidence_id']))
    if not groups:
        return None
    lines, claims, count = [], [], 0
    for (relation, subject), pairs in groups.items():
        pairs = pairs[:max(0, MAX_EXTRACT_LINES - count)]
        if not pairs:
            break
        count += len(pairs)
        items = [f'{name} [{numbers[eid]}]' for name, eid in pairs]
        lines.append(f'{subject} {RELATION_LABELS[relation]}: ' + '; '.join(items) + '.')
        claims += [dict(text=f'{subject} {RELATION_LABELS[relation]} {name}', evidence_ids=[eid]) for name, eid in pairs]
    caution = ('Danh sách lấy trực tiếp từ dữ liệu quan hệ đã duyệt và nguồn được dẫn, không phải bản diễn đạt của mô hình; '
               'chưa xác nhận đây là toàn bộ.')
    return dict(status='DRAFT_READY', reason_code='GRAPH_RELATIONS_EXTRACT',
                message='Trả danh sách quan hệ đã duyệt khi bước diễn đạt không được xác minh.',
                draft='\n\n'.join(lines + [caution]), claims=claims, citations=citations, cautions=[caution], presentation=None)



def append_graph_extract(answer, facts, pack, relation_types):
    """Keep verified relationships alongside a financial fallback, with shared citations."""
    extract = graph_relations_extract(facts, pack, relation_types)
    if extract is None:
        return
    citations = answer.setdefault('citations', [])
    by_id = {c['evidence_id']: c['citation_number'] for c in citations}
    remap = {}
    next_number = max((c['citation_number'] for c in citations), default=0) + 1
    for citation in extract['citations']:
        eid = citation['evidence_id']
        if eid not in by_id:
            by_id[eid] = next_number
            next_number += 1
            citations.append({**citation, 'citation_number': by_id[eid]})
        remap[citation['citation_number']] = by_id[eid]
    text = re.sub(r'\[(\d+)\]', lambda match: '[' + str(remap[int(match[1])]) + ']', extract['draft'])
    answer['draft'] += '\n\n' + text
    answer.setdefault('claims', []).extend(extract['claims'])
    answer.setdefault('cautions', []).extend(extract['cautions'])
    answer.setdefault('trace', []).append(dict(event='both_verified_graph_extract_appended'))


class Neo4jChatRetriever:
    """Reuse the viewer's READY/read-only contract and WBS06 source replay."""
    def __init__(self, retriever, reader_factory, ticker_map_factory=None, *, graph_version_id=None):
        self.retriever = retriever
        self.reader_factory = reader_factory
        self.ticker_map_factory = ticker_map_factory
        self.graph_version_id = graph_version_id

    def _pinned_versions(self, reader, corpus_id, index_id):
        versions = [v for v in reader.versions(include_evaluation=True) if v.get('graph_version_id') == self.graph_version_id]
        if (len(versions) != 1 or versions[0].get('status') != 'READY'
                or versions[0].get('corpus_id') != corpus_id
                or versions[0].get('index_version_id') != index_id):
            raise GraphChatError('GRAPH_PIN_MISMATCH')
        return versions

    async def check_pin(self, corpus_id, index_id):
        await asyncio.to_thread(lambda: self._pinned_versions(self.reader_factory(), corpus_id, index_id))

    def _query(self, scope, corpus_id, index_id, earlier_corpora=()):
        reader = self.reader_factory()
        pinned = getattr(self, 'graph_version_id', None)
        # A graph built for an earlier frozen corpus stays usable after the serving corpus moves on (an admin
        # news run publishes a new corpus): its facts are only used when every source replays in the current one.
        versions = self._pinned_versions(reader, corpus_id, index_id) if pinned else [
                    v for v in reader.versions() if v['status'] == 'READY'
                    and not v.get('evaluation_only')
                    and (v.get('serving_scope') == SOURCE_SCOPE
                         or (v.get('corpus_id') == corpus_id and v.get('index_version_id') == index_id)
                         or (v.get('corpus_id') in earlier_corpora and v.get('corpus_id') != corpus_id))]
        concrete_period=any(re.fullmatch(r'\d{4}(?:-Q[1-4])?',p) for p in scope.periods)
        consolidated=[v for v in versions if v.get('source_projection')=='CONSOLIDATED_LATEST_SOURCES']
        if not pinned and concrete_period:
            versions=[v for v in versions if v.get('source_projection')!='CONSOLIDATED_LATEST_SOURCES']
        elif not pinned and consolidated:
            newest=max(consolidated,key=lambda v:(v.get('published_at') or '',v['graph_version_id']))
            versions=[v for v in versions if v.get('serving_scope')!=SOURCE_SCOPE or v is newest]
        if len(versions) > 8:
            raise GraphChatError('GRAPH_VERSION_SCOPE_AMBIGUOUS')
        tickers = (self.ticker_map_factory() if self.ticker_map_factory
                   and any(v.get('serving_scope') != SOURCE_SCOPE for v in versions) else {})
        by_ticker = {ticker: ident for ident, ticker in tickers.items()}
        facts, truncated = [], False
        name = scope.person_name
        for version in versions:
            gid = version['graph_version_id']
            source_scoped = version.get('serving_scope') == SOURCE_SCOPE
            roots = []
            if name:
                # A folded search mention never becomes a canonical identity.
                people, cut = reader.entities(gid, '', 'Person', 200)
                if cut:
                    raise GraphChatError('GRAPH_PERSON_SEARCH_TRUNCATED')
                roots = [p for p in people if _normalize(p['label']) == _normalize(name)]
            else:
                for ticker in scope.companies:
                    lookup = ticker if source_scoped else by_ticker.get(ticker, ticker)
                    candidates, cut = reader.entities(gid, lookup, 'Company', 50)
                    if cut:
                        raise GraphChatError('GRAPH_COMPANY_SEARCH_TRUNCATED')
                    roots.extend(n for n in candidates if ticker in n.get('aliases', [])
                                 or n.get('attributes', {}).get('symbol') == ticker
                                 or tickers.get(n['id']) == ticker
                                 or n['label'] == ticker)
            types = scope.relation_types or None
            periods = scope.periods
            concrete = [p for p in periods if re.fullmatch(r'\d{4}(?:-Q[1-4])?', p)]
            symbolic = [p for p in periods if p not in concrete]
            if any(p not in ('LATEST_AVAILABLE_PERIOD', 'LATEST_PUBLISHED_PERIOD', 'CURRENT') for p in symbolic):
                raise GraphChatError('GRAPH_UNSUPPORTED_PERIOD')
            if source_scoped and any('-Q' in p for p in concrete):
                continue  # A report year is not a quarter of office.
            start, end = (None, None) if source_scoped else _period_window(concrete)
            for root in roots:
                edges, cut = reader.neighborhood(gid, root['id'], hops=1,
                    relation_types=types, start=start, end=end, limit=200 if source_scoped else 100)
                truncated |= cut
                nodes = reader.nodes(gid, [ident for e in edges for ident in (e['subject_id'], e['object_id'])])
                for edge in edges:
                    if types and edge.get('relation_type') not in types:
                        continue
                    # Neighborhood discovery is undirected; ownership is not.
                    # Person -> company and symmetric cooperation stay untouched.
                    if edge.get('relation_type') in ('HAS_SUBSIDIARY', 'HAS_ASSOCIATE'):
                        endpoint = 'object_id' if getattr(scope, 'relation_direction', None) == 'INCOMING' else 'subject_id'
                        if edge[endpoint] != root['id']:
                            continue
                    attrs = edge.get('attributes') or {}
                    if source_scoped and concrete and str(attrs.get('source_report_year')) not in concrete:
                        continue
                    if source_scoped:
                        report_reviewed=(edge.get('review_status')=='SOURCE_REVIEWED'
                            and attrs.get('source_review_status')=='APPROVED_IN_SOURCE_REPORT')
                        official_verified=(version.get('contract_version')=='official-person-source-claims-v1'
                            and edge.get('review_status')=='SOURCE_VERIFIED'
                            and attrs.get('source_review_status')=='VERIFIED_EXACT_OFFICIAL_SOURCE'
                            and attrs.get('verification_method') in {'EXACT_OFFICIAL_HTML_CARD_V1','EXACT_OFFICIAL_REPORT_SPAN_V1'}
                            and attrs.get('observed_at'))
                        if ((not report_reviewed and not official_verified)
                                or attrs.get('identity_scope') != 'SOURCE_OCCURRENCE'
                                or attrs.get('time_scope') != 'SOURCE_DOCUMENT_NOT_CURRENT_OFFICE'):
                            raise GraphChatError('GRAPH_UNREVIEWED_RELATION')
                    elif not edge.get('reviewer') or not edge.get('reviewed_at'):
                        raise GraphChatError('GRAPH_UNREVIEWED_RELATION')
                    subject, object_ = nodes.get(edge['subject_id']), nodes.get(edge['object_id'])
                    if not subject or not object_:
                        raise GraphChatError('GRAPH_ENDPOINT_MISSING')
                    companies = [n for n in (subject, object_) if n['type'] == 'Company']
                    symbols = [n.get('attributes', {}).get('symbol') or tickers.get(n['id']) or next(
                        (a for a in n.get('aliases', []) if a in scope.companies), None) for n in companies]
                    if scope.companies and not set(scope.companies).intersection(symbols):
                        continue
                    facts.append(dict(graph_version_id=gid, relation_id=edge['relation_id'],
                        origin_corpus_id=version.get('corpus_id'),
                        relation_type=edge['relation_type'], subject=subject['label'], object=object_['label'],
                        position=attrs.get('position'), source_report_year=attrs.get('source_report_year'),
                        position_code=attrs.get('position_code'),
                        event_date=str(edge.get('as_of') or edge.get('valid_from') or attrs.get('event_date') or ''),
                        official_observed_at=attrs.get('observed_at') if source_scoped and version.get('contract_version')=='official-person-source-claims-v1' and attrs.get('verification_method')=='EXACT_OFFICIAL_HTML_CARD_V1' else None,
                        source_scoped=source_scoped, companies=[s for s in symbols if s],
                        evidence=edge.get('evidence') or []))
        unique = {(f['graph_version_id'], f['relation_id']): f for f in facts}
        event_only = (scope.relation_types == ['INVOLVES'])
        if event_only:
            # Event streams accumulate over time; keep the newest bounded slice so
            # verified events always pass through AI without tripping relation/evidence caps.
            selected = sorted(
                unique.values(),
                key=lambda f: (f.get('event_date') or '', f['relation_id']),
                reverse=True,
            )[:MAX_EVENT_RELATIONS]
        else:
            if truncated or len(unique) > 100:
                raise GraphChatError('GRAPH_RESULT_TRUNCATED')
            selected = list(unique.values())
        # A complete official leadership snapshot supersedes earlier source-role
        # listings for latest questions; historical report-year queries remain separate.
        if not any(re.fullmatch(r'\d{4}(?:-Q[1-4])?',p) for p in scope.periods):
            snapshots={}
            for fact in selected:
                if fact.get('official_observed_at'):
                    for company in fact['companies']:
                        snapshots[company]=max(snapshots.get(company,''),fact['official_observed_at'])
            selected=[f for f in selected if f['relation_type']!='HOLDS_ROLE' or all(
                company not in snapshots or f.get('official_observed_at')==snapshots[company] for company in f['companies'])]
        if (scope.position_code and scope.relation_types == ['HOLDS_ROLE']
                and any(p in ('LATEST_AVAILABLE_PERIOD', 'LATEST_PUBLISHED_PERIOD') for p in scope.periods)):
            # Resolve latest before filtering the requested role. Otherwise an
            # absent role in the latest report can resurrect an older holder.
            latest = {}
            for fact in selected:
                year = str(fact.get('source_report_year') or '')
                if fact['source_scoped'] and re.fullmatch(r'(?:19|20)\d{2}', year):
                    for company in fact['companies']:
                        latest[company] = max(latest.get(company, ''), year)
            selected = [f for f in selected if not f['source_scoped'] or all(
                company not in latest or str(f.get('source_report_year')) == latest[company]
                for company in f['companies'])]
        return [f for f in selected if position_matches(f.get('position'), scope.position_code, f.get('position_code'))]

    async def _replay(self, reader, raw, fact, cid, iid):
        """Rebind a release alias only after replaying the original graph source.

        An ID match or matching quote alone is insufficient: original review
        evidence, whole-source SHA, chunk SHA and logical source must agree.
        """
        origin = raw.get('corpus_id') or fact.get('origin_corpus_id')
        if not origin:
            raise GraphChatError('GRAPH_SOURCE_CORPUS_MISSING')
        if ('wbs06-row', str(raw['chunk_id']), str(origin)) not in reader.cache:
            await reader.prefetch([raw['chunk_id']], origin)
        original = await reader.read_current(raw['chunk_id'], origin)
        if fact['source_scoped']:
            ref = Evidence.model_validate({k: raw[k] for k in Evidence.model_fields})
            compare_source(ref, original)
        elif (raw.get('document_id') != original.document_id
                or raw.get('document_version') != original.document_version
                or not raw.get('quote') or raw['quote'] not in original.text):
            raise GraphChatError('GRAPH_SOURCE_MISMATCH')
        original_row = reader.cache[('wbs06-row', str(raw['chunk_id']), str(origin))]
        if str(origin) == cid and original.index_version_id == iid:
            return original, original_row
        loc = original_row['locator_json']
        loc = json.loads(loc) if isinstance(loc, str) else loc
        source_doc = (loc.get('reconstruction') or {}).get('document_id')
        if not source_doc:
            raise GraphChatError('GRAPH_SOURCE_VERSION_MISMATCH')
        # Several facts can cite different spans of the same original chunk.
        # Cache only its release-alias lookup in this transaction's reader;
        # every evidence reference above and every source check below still run.
        alias_key=('graph-release-alias',str(origin),str(raw['chunk_id']),cid,iid)
        chunk_id=reader.cache.get(alias_key)
        if chunk_id is None:
            matches = await reader.connection.fetch('''SELECT t.chunk_id::text AS chunk_id
            FROM text_chunks t JOIN documents d USING(document_id)
            JOIN corpus_documents cd ON cd.document_id=d.document_id AND cd.document_hash=d.sha256
            JOIN corpus_versions cv ON cv.corpus_version_id=cd.corpus_version_id AND cv.index_version_id=t.index_version_id
            JOIN index_versions i ON i.index_version_id=t.index_version_id
            WHERE cv.corpus_version_id=$1::uuid AND t.index_version_id=$2::uuid
              AND cv.status='FROZEN' AND i.status='ACTIVE' AND t.superseded_at IS NULL
              AND t.content_hash=$3 AND t.locator_json=$4::jsonb
              AND t.locator_json->>'source_table'=$5
              AND t.locator_json->>'source_id'=$6
              AND t.locator_json->'reconstruction'->>'document_id'=$7
                LIMIT 2''', uuid.UUID(cid), uuid.UUID(iid), original.content_hash,
                json.dumps(loc), loc['source_table'], loc['source_id'], source_doc)
            if len(matches) != 1:
                raise GraphChatError('GRAPH_SOURCE_NOT_IN_ACTIVE_CORPUS')
            chunk_id = matches[0]['chunk_id']
        if ('wbs06-row',chunk_id,cid)not in reader.cache:
            await reader.prefetch([chunk_id], cid)
        current = await reader.read_current(chunk_id, cid)
        if (current.index_version_id != iid or current.source_sha256 != original.source_sha256
                or current.content_hash != original.content_hash or current.text != original.text):
            raise GraphChatError('GRAPH_SOURCE_VERSION_MISMATCH')
        reader.cache[alias_key]=chunk_id
        return current, reader.cache[('wbs06-row', chunk_id, cid)]

    async def _earlier_corpora(self, cid):
        """Other frozen corpora a graph may have been built for. Failing to list them only disables the carry-over."""
        try:
            rows = await self.retriever.pool.fetch(
                "SELECT corpus_version_id::text AS id FROM corpus_versions WHERE status IN ('FROZEN','ARCHIVED') AND corpus_version_id<>$1::uuid", cid)
        except Exception:
            return frozenset()
        return frozenset(r['id'] for r in rows)

    @stage('retrieval', 'graph')
    async def retrieve(self, scope):
        corpus = await self.retriever._corpus()
        cid, iid = str(self.retriever.corpus_version_id), str(corpus['index_version_id'])
        earlier = frozenset() if getattr(self, 'graph_version_id', None) else await self._earlier_corpora(cid)
        facts = await asyncio.to_thread(self._query, scope, cid, iid, earlier)
        items, verified_facts, replayed_sources = {}, [], {}
        async with self.retriever.pool.acquire() as conn:
            async with conn.transaction(readonly=True, isolation='repeatable_read'):
                reader = PostgresSourceReader(conn)
                refs = [r for fact in facts for r in fact['evidence']]
                # Pin every source to the chat's current corpus, not a graph-supplied corpus.
                await reader.prefetch([r['chunk_id'] for r in refs], cid)
                origins={}
                for fact in facts:
                    for raw in fact['evidence']:
                        origin=raw.get('corpus_id') or fact.get('origin_corpus_id')
                        if origin and str(origin)!=cid:
                            origins.setdefault(str(origin),[]).append(raw['chunk_id'])
                for origin,ids in origins.items():
                    await reader.prefetch(ids,origin)
                for fact in facts:
                    if scope.relation_types == ['INVOLVES'] and len(items) >= 20:
                        break
                    if not fact['evidence']:
                        raise GraphChatError('GRAPH_EVIDENCE_MISSING')
                    evidence_ids = []
                    bindings = []
                    carried = fact.get('origin_corpus_id') in earlier
                    async def replay(raw):
                        # Facts of one report share their evidence; replaying a source once is enough.
                        key = (json.dumps(raw, sort_keys=True, default=str), fact['source_scoped'], fact.get('origin_corpus_id'))
                        if key not in replayed_sources:
                            replayed_sources[key] = await self._replay(reader, raw, fact, cid, iid)
                        return replayed_sources[key]
                    try:
                        replayed = [(raw, *await replay(raw)) for raw in fact['evidence']]
                        if any(source.index_version_id != iid or not source.active for _, source, _ in replayed):
                            raise GraphChatError('GRAPH_SOURCE_VERSION_MISMATCH')
                    except (GraphChatError, SourceProblem):
                        if carried:
                            continue     # an earlier graph's fact whose source is no longer identical: not used
                        raise
                    if scope.source_type == 'NEWS' and any(row['doc_type'] != 'NEWS' for _, _, row in replayed):
                        continue  # A request for news cannot be supported by an annual report.
                    for raw, source, row in replayed:
                        loc = row['locator_json']
                        loc = json.loads(loc) if isinstance(loc, str) else copy.deepcopy(loc)
                        item = dict(evidence_id=source.chunk_id, chunk_id=source.chunk_id,
                            source_id=source.document_id, source_type=citation_source_type(row['doc_type'], loc), title=row['title'],
                            passage=source.text, source_sha256=source.source_sha256,
                            content_sha256=source.content_hash, source_verified=True, locator=loc,
                            source_url=row['source_url'], score=dict(type='RRF', value=1.0))
                        items[source.chunk_id] = item
                        if source.chunk_id in evidence_ids:
                            continue         # the same source quoted again adds nothing
                        evidence_ids.append(source.chunk_id)
                        bindings.append(dict(origin_chunk_id=raw['chunk_id'], chunk_id=source.chunk_id,
                            content_hash=source.content_hash, source_sha256=source.source_sha256))
                    verified_facts.append({k: v for k, v in fact.items() if k != 'evidence'}
                                          | dict(evidence_ids=list(dict.fromkeys(evidence_ids)), source_bindings=bindings))
        if len(items) > 30:
            raise GraphChatError('GRAPH_EVIDENCE_LIMIT')
        pack = dict(schema_version='1.1', query_id=str(uuid.uuid4()), corpus_version_id=cid,
                    data_version=dict(kind='INDEX', id=iid), items=list(items.values()),
                    retrieval_backend='neo4j_source_replay')
        if items:
            prepare_evidence(pack)
        return pack, verified_facts


class WebChatRouter:
    def __init__(self, planner_factory, graph_retriever, content_retriever, *, timeout=30):
        self.planner_factory = planner_factory
        self.graph_retriever = graph_retriever
        self.content_retriever = content_retriever
        self.timeout = timeout

    @staticmethod
    def _asks_for_news(question):
        padded = f' {_normalize(question)} '
        return any(f' {phrase} ' in padded for phrase in ('tin tuc', 'bai bao', 'bao chi'))

    async def _only_a_metric_question(self, question, context):
        """True when the graph route was chosen only because of words inside a metric name.

        "LNST thuộc cổ đông công ty mẹ" and "vốn chủ sở hữu" contain "cổ đông", "công ty mẹ", "sở hữu".
        Take the metric names out and ask the planner again: if it no longer wants the graph, the question
        is a plain financial one and belongs to the established pipeline.
        """
        from .metric_vocabulary import find_metrics, without_metrics
        from .retrieval_flow.intent import _fold
        folded = _fold(question)
        if not find_metrics(folded):
            return False
        rest = without_metrics(folded)
        try:
            again = await asyncio.wait_for(asyncio.to_thread(lambda: self.planner_factory().decide(
                rest, context=session_scope(context), request_id=str(uuid.uuid4()))), self.timeout)
        except Exception:
            return False
        return again.route not in ('GRAPH', 'BOTH')

    def _document_question(self, question, context):
        """True when the established parser reads this as a question about statements or the annual report:
        it would search them, or ask which statement metric is meant.

        Never true for a news request, so a relationship question cannot turn into news retrieval.
        """
        if self._asks_for_news(question):
            return False
        from .live_research import analyze_live
        try:
            decision = analyze_live(question, context)
        except Exception:
            return False
        source = decision['scope'].get('source_type')
        if decision['decision'] == 'SEARCH':
            return source in ('BCTC', 'BCTN')
        return (decision['decision'] == 'ASK_CLARIFICATION' and source == 'BCTC'
                and decision['reason_code'] in ('MISSING_METRIC', 'MULTIPLE_METRICS'))

    async def _content_fallback(self, question, scope, trace):
        """An empty graph may still have matching, verified source text.

        Keep explicit source/date/accounting filters. This does not publish a
        new graph relation or bypass source replay on a failed graph request.
        """
        source = scope.get('source_type')
        if not scope.get('companies'):
            return False, None
        from .live_research import analyze_live
        resolved=analyze_live(question)
        explicit=resolved['scope']
        if self._asks_for_news(question) or (
                (scope.get('topic') == 'EVENT_IMPACT' or scope.get('relation_types') == ['INVOLVES'])
                and not scope.get('metric_code')):
            source='NEWS'
        elif source not in ('BCTC','BCTN','NEWS','COMPANY_PROFILE'):source='CONTENT'
        content_scope=copy.deepcopy(scope)
        content_scope.update(source_type=source,periods=scope.get('periods') or ['LATEST_AVAILABLE_PERIOD'],
            metric_code=scope.get('metric_code') if source=='BCTC' else None,
            reporting_entity=scope.get('reporting_entity') or 'UNKNOWN')
        if self._asks_for_news(question):
            # Publication dates are not report years. Preserve the calendar
            # request resolved from the original wording for the NEWS reader.
            if explicit.get('_market_request'):
                content_scope['_market_request']=copy.deepcopy(explicit['_market_request'])
                day=explicit['_market_request'].get('day')
                content_scope['periods']=[day] if day else explicit.get('periods') or ['LATEST_AVAILABLE_PERIOD']
        trace['vector_calls'] += 1
        trace['recovery']={'from':'GRAPH','to':source,'reason':'NO_VERIFIED_RELATIONS'}
        lookup_question=question
        role_code = scope.get('position_code')
        role_labels = {
            'BOARD_CHAIR': 'Chủ tịch hội đồng quản trị',
            'DEPUTY_BOARD_CHAIR': 'Phó Chủ tịch hội đồng quản trị',
            'AUDIT_CHAIR': 'Chủ tịch Ủy ban kiểm toán',
            'CEO': 'Tổng giám đốc',
            'DEPUTY_CEO': 'Phó Tổng giám đốc',
            'CFO': 'Giám đốc tài chính',
            'CTO': 'Giám đốc công nghệ',
            'COO': 'Giám đốc vận hành',
            'CHRO': 'Giám đốc nhân sự',
            'CIO': 'Giám đốc thông tin',
            'CMO': 'Giám đốc tiếp thị',
            'CRO': 'Giám đốc quản trị rủi ro',
            'CHIEF_ACCOUNTANT': 'Kế toán trưởng',
            'SUPERVISORY_CHAIR': 'Trưởng Ban kiểm soát',
            'DEPUTY_SUPERVISORY_CHAIR': 'Phó Trưởng Ban kiểm soát',
            'SUPERVISORY_BOARD': 'Thành viên Ban kiểm soát',
            'INDEPENDENT_BOARD_MEMBER': 'Thành viên Hội đồng quản trị độc lập',
            'COMPANY_SECRETARY': 'Thư ký công ty',
            'GOVERNANCE_OFFICER': 'Người phụ trách quản trị công ty',
            'LEGAL_REPRESENTATIVE': 'Người đại diện theo pháp luật',
            'SPOKESPERSON': 'Người công bố thông tin',
        }
        if role_code in role_labels:
            from .followup_scope import company_continuation
            from .hybrid_router.decision_engine import DEFAULT_COMPANIES
            if company_continuation(question, scope['companies'], DEFAULT_COMPANIES):
                lookup_question = f"Ai là {role_labels[role_code]} {', '.join(scope['companies'])}?"
            elif role_code == 'CEO':
                raw_fold = ''.join(c for c in unicodedata.normalize('NFD', question.lower().replace('đ', 'd')) if unicodedata.category(c) != 'Mn')
                if 'tong giam doc' not in raw_fold and 'ceo' not in raw_fold:
                    lookup_question = re.sub(r'(?i)\bgiám\s+đốc\b|\bgiam\s+doc\b', 'Tổng giám đốc', question)
        try:
            lookup=self.content_retriever.retrieve(lookup_question,content_scope)
            content = await asyncio.wait_for(lookup, min(self.timeout,20))
        except TimeoutError as exc:
            raise GraphChatError('CONTENT_FALLBACK_TIMEOUT') from exc
        if not content['items']:
            return True, None
        prepare_evidence(content)
        return True, content

    async def answer(self, question, context, *, provider, limits, budget):
        # Existing source-reference and new-session commands retain their contracts.
        if (_normalize(question) in ('moi', 'new') or re.fullmatch(
                r'(?:nguon(?: dau| o dau| nao| cua cau (?:tra loi )?(?:truoc|vua roi))?|xem nguon|cho (?:toi |minh |t )?xem nguon|trich dan(?: dau| nao)?)',
                _normalize(question))):
            return None
        if (context or {}).get('source_type') == 'BCTC' and (context or {}).get('metric_code'):
            from .followup_scope import company_continuation
            from .hybrid_router.decision_engine import DEFAULT_COMPANIES
            from .input_normalization import registered_symbols
            if company_continuation(question, registered_symbols(), DEFAULT_COMPANIES):
                # A company-only correction retains the financial slots. Do not
                # classify the short reply as a new relationship search.
                return None
        try:
            plan = await asyncio.wait_for(asyncio.to_thread(lambda: self.planner_factory().decide(
                question, context=session_scope(context), request_id=str(uuid.uuid4()))), self.timeout)
        except Exception:
            # A failed classifier must not disable the established price/financial
            # service, nor silently turn a relationship request into NEWS retrieval.
            resolved = ScopeResolver().resolve(question, session_scope(context))
            if resolved.route_hint not in ('GRAPH', 'BOTH'):
                return None
            return dict(request_id=str(uuid.uuid4()), query_id=None, execution_mode='LIVE',
                b1_decision='SEARCH', status='SYSTEM_UNAVAILABLE', reason_code='CHAT_ROUTER_UNAVAILABLE',
                message='Bộ định tuyến tra cứu quan hệ tạm thời chưa khả dụng. Vui lòng thử lại.',
                scope=resolved.scope.model_dump(), evidence_pack=None, errors=[],
                hybrid_router=dict(route=resolved.route_hint, tasks=[], graph_calls=0, vector_calls=0))
        if plan.reason_code == 'AMBIGUOUS_COMPANY_MEMBERS':
            # The existing clarification handler supplies selectable groups and
            # persists the pending choice; do not generate from an arbitrary route.
            return None
        if plan.route not in ('GRAPH', 'BOTH'):
            if not (plan.route == 'CLARIFY' and (context or {}).get('_hybrid_context')
                    and plan.scope.topic != 'FINANCIAL_RESEARCH'):
                return None
        if plan.route in ('GRAPH', 'BOTH') and await self._only_a_metric_question(question, context):
            return None
        scope = plan.scope.model_dump()
        scope['_hybrid_context'] = copy.deepcopy(plan.scope.model_dump())
        trace = dict(route=plan.route, route_reason=plan.route_reason, model_version=plan.model_version,
                     tasks=[t.model_dump() for t in plan.tasks], graph_calls=0, vector_calls=0)
        result = dict(request_id=plan.request_id, query_id=None, execution_mode='LIVE',
            b1_decision=plan.decision, status=plan.decision, reason_code=plan.reason_code,
            message=plan.clarification_question or '', scope=scope, evidence_pack=None,
            errors=[], hybrid_router=trace)
        if plan.route == 'CLARIFY':
            result['clarification'] = plan.clarification_question
            return result
        try:
            trace['graph_calls'] += 1
            stale = None
            graph_scope = plan.scope
            if (not graph_scope.relation_types
                    and any(t.adapter == 'GRAPH' and t.operation == 'resolve_event_entities' for t in plan.tasks)):
                graph_scope = graph_scope.model_copy(update={'relation_types': ['INVOLVES']})
                scope['relation_types'] = ['INVOLVES']
            try:
                pack, facts = await asyncio.wait_for(self.graph_retriever.retrieve(graph_scope), self.timeout)
            except GraphChatError as exc:
                if exc.code not in STALE_SOURCE_CODES:
                    raise
                # The graph's source no longer replays identically in the serving corpus (a report was
                # re-ingested). The relation cannot be trusted, but the report text can still answer.
                stale = exc
                pack, facts = dict(items=[]), []
                trace['graph_source_stale'] = exc.code
            fallback = None
            if not pack['items']:
                if self._document_question(question, context):
                    # Nothing verified in the graph and the established parser reads this as a statement or
                    # annual-report question: let that pipeline answer it with its own scope and checks.
                    return None
                searched, fallback = await self._content_fallback(question, scope, trace)
                if fallback is None:
                    if stale is not None:
                        raise stale          # nothing verifiable in the report text either
                    if searched:
                        result.update(status='NO_DATA', reason_code='NO_DATA',
                                      message='Chưa tìm thấy bằng chứng phù hợp trong corpus cho đúng mã, kỳ và chỉ tiêu này.')
                    else:
                        result.update(status='NO_DATA', reason_code='GRAPH_NO_VERIFIED_RELATIONS',
                                      message='Chưa tìm thấy quan hệ có nguồn đã kiểm tra trong phạm vi bạn hỏi.')
                    return result
            if fallback is None:
                prepare_evidence(pack)
                scope['graph_relations'] = facts
                scope['graph_time_scope'] = 'SOURCE_DOCUMENT_NOT_CURRENT_OFFICE'
                if plan.route == 'BOTH':
                    for task in plan.tasks:
                        if task.adapter == 'GRAPH':
                            continue
                        requested = task.params.get('companies') or sorted({c for f in facts for c in f['companies']})
                        if task.params.get('company_scope_policy') == 'RELATED_COMPANIES':
                            # Never invent ticker mappings from names/path endpoints. The related companies
                            # (e.g. unlisted subsidiaries) have no ticker, so their own profiles are not
                            # searched; the verified graph relations still answer the question.
                            trace['related_companies_unmapped'] = True
                            continue
                        content_scope = dict(companies=requested, periods=scope['periods'],
                            metric_code=None if scope.get('source_type') == 'BCTN' else scope.get('metric_code'),
                            reporting_entity=scope.get('reporting_entity') or 'UNKNOWN',
                            source_type='COMPANY_PROFILE' if scope.get('topic') == 'COMPANY_PROFILE_WITH_RELATIONSHIPS' else 'BCTN' if scope.get('source_type') == 'BCTN' else 'BCTC' if scope.get('metric_code') else 'NEWS')
                        trace['vector_calls'] += 1
                        content = await asyncio.wait_for(self.content_retriever.retrieve(question, content_scope), self.timeout)
                        prepare_evidence(content)
                        if (content['corpus_version_id'] != pack['corpus_version_id']
                                or content['data_version'] != pack['data_version']):
                            raise GraphChatError('GRAPH_VECTOR_VERSION_MISMATCH')
                        merged = {i['evidence_id']: i for i in pack['items']}
                        for item in content['items']:
                            existing = merged.get(item['evidence_id'])
                            if existing:
                                # The same verified chunk can rank differently in
                                # graph and Vector; ranking is not source identity.
                                if any(existing.get(k) != item.get(k) for k in (
                                        'chunk_id','source_id','source_type','source_sha256',
                                        'content_sha256','locator','passage','title')):
                                    raise GraphChatError('GRAPH_VECTOR_EVIDENCE_CONFLICT')
                            else:
                                merged[item['evidence_id']] = item
                        pack['items'] = list(merged.values())
                        pack['retrieval_backend'] = 'neo4j_and_vector'
                prepare_evidence(pack)
        except TimeoutError:
            result.update(status='SYSTEM_UNAVAILABLE', reason_code='GRAPH_CHAT_TIMEOUT',
                          message='Tra cứu quan hệ quá thời gian chờ. Vui lòng thử lại.')
            return result
        except (GraphChatError, SourceProblem, CitationError, ReconstructionError) as exc:
            if exc.code in ('EMBEDDING_WARMING', 'EMBEDDING_INIT_FAILED'):
                result.update(status='SYSTEM_UNAVAILABLE', reason_code=exc.code,
                              message='Bộ tìm kiếm đang khởi tạo mô hình. Vui lòng thử lại sau ít phút.'
                              if exc.code == 'EMBEDDING_WARMING' else 'Chưa khởi tạo được mô hình tìm kiếm. Vui lòng kiểm tra trạng thái hệ thống.')
                return result
            if exc.code == 'CONTENT_FALLBACK_TIMEOUT':
                result.update(status='SYSTEM_UNAVAILABLE', reason_code=exc.code,
                              message='Tìm văn bản nguồn quá thời gian chờ. Vui lòng thử lại.')
                return result
            result.update(status='INSUFFICIENT_EVIDENCE', reason_code=exc.code,
                          message='Chưa xác minh được quan hệ với nguồn của kho dữ liệu đang dùng.')
            return result
        except Exception:
            result.update(status='SYSTEM_UNAVAILABLE', reason_code='GRAPH_CHAT_UNAVAILABLE',
                          message='Dịch vụ tra cứu quan hệ tạm thời chưa khả dụng. Vui lòng thử lại.')
            return result
        if fallback is not None:
            result.update(status='EVIDENCE_READY', reason_code='GRAPH_EMPTY_CONTENT_FALLBACK', query_id=fallback['query_id'],
                          evidence_pack=fallback, retrieval_backend=fallback.get('retrieval_backend', 'vector'))
            return await complete_retrieval(question, result, provider=provider, limits=limits, budget=budget)
        result.update(status='EVIDENCE_READY', reason_code='GRAPH_EVIDENCE_READY', query_id=pack['query_id'],
                      evidence_pack=pack, retrieval_backend=pack['retrieval_backend'])
        answer = await complete_retrieval(question, result, provider=provider, limits=limits, budget=budget)
        answering = answer.get('answering') or {}
        if answering.get('verification'):
            # B3 verified the final presented draft. Do not append facts afterwards
            # or replace a rejected draft with an unverified graph fallback.
            return answer
        if (plan.route == 'BOTH' and answering.get('status') == 'DRAFT_READY'
                and answering.get('reason_code') in ('SOURCE_EXTRACT_FALLBACK', 'PARTIAL_CLAIMS')):
            append_graph_extract(answering, facts, pack, scope.get('relation_types'))
        empty_list=(plan.route=='GRAPH' and answering.get('status')=='DRAFT_READY'
            and set(scope.get('relation_types') or []) <= {'HAS_SUBSIDIARY','HAS_ASSOCIATE'}
            and bool(re.search(r'\b(?:bao gom|nhu sau)\s*:\s*$',
                _normalize(re.sub(r'\[\d+\]','',answering.get('draft') or '')).strip())))
        if ((answering.get('status') != 'DRAFT_READY' or empty_list)
                and answer.get('answering') is not None):
            extract = graph_relations_extract(facts, pack, scope.get('relation_types'))
            if extract:
                answer['answering'].update(extract)
                answer['answering'].setdefault('manifest', {})['response_mode'] = 'GRAPH_RELATIONS'
                answer['answering'].setdefault('trace', []).append(dict(event='graph_relations_extract',
                    generation_failure=answer['answering'].get('reason_code')))
                return answer
        if (answer.get('answering') or {}).get('status') == 'DRAFT_READY':
            anchor_graph_time(answer['answering'])
            caution = (
                'Thông tin sự kiện theo tài liệu được dẫn; chưa xác nhận đây là toàn bộ sự kiện liên quan.'
                if scope.get('relation_types') == ['INVOLVES']
                else 'Thông tin theo tài liệu được dẫn; chưa xác nhận chức vụ hiện tại hoặc toàn bộ nhân sự.'
            )
            if trace.get('related_companies_unmapped'):
                caution += ' Chưa có hồ sơ riêng của từng công ty liên quan vì chúng chưa có mã chứng khoán trong dữ liệu.'
            answer['answering']['draft'] += '\n\n' + caution
            answer['answering']['cautions'].append(caution)
        return answer
