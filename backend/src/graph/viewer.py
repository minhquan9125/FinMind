"""Read-only Neo4j queries behind the WBS15 Graph Viewer API (contract graph-viewer-v1)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from neo4j import Query

from .relation_retrieval import RelationRetrieval

NODE_TYPES = ('Company', 'Person', 'Event')
SOURCE_SCOPE = 'SOURCE_DOCUMENT_ASSERTIONS'
EVALUATION_SOURCE_SCOPE = 'H80_EVALUATION_ASSERTIONS'
SOURCE_TYPES = {'HOLDS_ROLE', 'APPOINTS', 'DISMISSES', 'FORMER_ROLE', 'RESIGNS', 'REQUESTS_RESIGNATION'}


def _source_node(row):
    props = dict(row['props'])
    company = 'SourcePersonCompany' in row['labels']
    return {'id': props['key'], 'type': 'Company' if company else 'Person',
            'label': props['name'], 'aliases': [props['symbol']] if company else [],
            'attributes': props}


def _source_edge(row):
    raw = dict(row['relation'])
    attributes = {k: v for k, v in raw.items() if k not in ('evidence_json', 'key', 'graph_version_id')}
    return {'relation_id': raw['key'], 'subject_id': row['subject_id'], 'object_id': row['object_id'],
            'relation_type': raw['relation_type'], 'attributes': attributes,
            'as_of': None, 'valid_from': None, 'valid_to': None,
            'review_status': ('SOURCE_VERIFIED' if raw.get('source_review_status') == 'VERIFIED_EXACT_OFFICIAL_SOURCE' else 'SOURCE_REVIEWED'), 'reviewer': None, 'reviewed_at': None,
            'evidence': json.loads(raw['evidence_json'])}


class VersionNotFound(LookupError):
    pass


class VersionNotReady(LookupError):
    pass


def _node(row):
    return {
        'id': row['entity_id'],
        'type': next((t for t in row['labels'] if t in NODE_TYPES), None),
        'label': row['canonical_name'],
        'aliases': json.loads(row['aliases_json'] or '[]'),
        'attributes': json.loads(row['attributes_json'] or '{}'),
    }


class GraphViewerReader:
    def __init__(self, driver, *, database='neo4j', timeout_seconds=5.0):
        self.driver = driver
        self.database = database
        self.timeout_seconds = timeout_seconds
        self.retrieval = RelationRetrieval(driver, database=database, timeout_seconds=timeout_seconds)

    def _run(self, cypher, **params):
        with self.driver.session(database=self.database, default_access_mode='READ') as session:
            return list(session.run(Query(cypher, timeout=self.timeout_seconds), **params))

    def versions(self, *, include_evaluation=False):
        rows = self._run('''MATCH (v:GraphVersion {status: 'READY'})
            OPTIONAL MATCH ()-[r:GRAPH_RELATION {graph_version_id: v.id}]->()
            RETURN v.id AS graph_version_id, v.status AS status, v.corpus_id AS corpus_id,
                   v.index_version_id AS index_version_id, v.contract_version AS contract_version,
                   count(r) AS relation_count, toString(v.published_at) AS published_at
            ORDER BY v.id''')
        source = self._run('''MATCH (v:SourcePersonGraphVersion {status:'READY'})
            WHERE v.serving_scope IN ['SOURCE_DOCUMENT_ASSERTIONS','H80_EVALUATION_ASSERTIONS']
              AND ($include_evaluation OR v.serving_scope='SOURCE_DOCUMENT_ASSERTIONS')
              AND v.contract IN ['person-source-claims-v1','official-person-source-claims-v1']
            OPTIONAL MATCH ()-[r:SOURCE_PERSON_CLAIM {graph_version_id:v.key}]->()
            WHERE r.source_review_status IN ['APPROVED_IN_SOURCE_REPORT','VERIFIED_EXACT_OFFICIAL_SOURCE']
            RETURN v.key AS graph_version_id, v.status AS status, v.contract AS contract_version,
                   CASE WHEN v.serving_scope='H80_EVALUATION_ASSERTIONS' THEN 'SOURCE_DOCUMENT_ASSERTIONS' ELSE v.serving_scope END AS serving_scope,
                   v.serving_scope='H80_EVALUATION_ASSERTIONS' AS evaluation_only,
                   v.source_projection AS source_projection, count(r) AS relation_count,
                   v.corpus_id AS corpus_id, v.index_version_id AS index_version_id,
                   toString(v.published_at) AS published_at ORDER BY v.key''', include_evaluation=include_evaluation)
        versions = [dict(row) for row in [*rows, *source]]
        def published(row):
            try:
                value = datetime.fromisoformat(row.get('published_at') or '')
                return value.replace(tzinfo=value.tzinfo or timezone.utc).timestamp()
            except (ValueError, TypeError):
                return float('-inf')
        return sorted(versions, key=lambda row: (-published(row), row['graph_version_id']))

    def ready_version(self, graph_version_id):
        """Return the version meta, or raise: unpublished data never reaches the viewer."""
        rows = self._run('''MATCH (v:GraphVersion {id: $id})
            RETURN v.id AS graph_version_id, v.status AS status, v.corpus_id AS corpus_id,
                   v.index_version_id AS index_version_id''', id=graph_version_id)
        if not rows:
            rows = self._run('''MATCH (v:SourcePersonGraphVersion {key:$id})
                WHERE v.serving_scope IN ['SOURCE_DOCUMENT_ASSERTIONS','H80_EVALUATION_ASSERTIONS']
                  AND v.contract IN ['person-source-claims-v1','official-person-source-claims-v1']
                RETURN v.key AS graph_version_id, v.status AS status, 'SOURCE_DOCUMENT_ASSERTIONS' AS serving_scope,
                       v.contract AS contract_version, v.corpus_id AS corpus_id, v.index_version_id AS index_version_id''', id=graph_version_id)
            if not rows:
                raise VersionNotFound(graph_version_id)
        meta = dict(rows[0])
        if meta['status'] != 'READY':
            raise VersionNotReady(graph_version_id)
        return meta

    def entities(self, graph_version_id, q, entity_type=None, limit=20):
        if self.ready_version(graph_version_id).get('serving_scope') == SOURCE_SCOPE:
            rows = self._run('''MATCH (e {graph_version_id:$v})
                WHERE (e:SourcePersonCompany OR e:SourcePersonOccurrence)
                  AND ($type IS NULL OR ($type='Company' AND e:SourcePersonCompany) OR ($type='Person' AND e:SourcePersonOccurrence))
                  AND (e.key=$q OR toLower(e.name) CONTAINS toLower($q) OR toLower(coalesce(e.symbol,'')) CONTAINS toLower($q))
                OPTIONAL MATCH (e)-[r:SOURCE_PERSON_CLAIM {graph_version_id:$v}]-()
                WHERE r.source_review_status IN ['APPROVED_IN_SOURCE_REPORT','VERIFIED_EXACT_OFFICIAL_SOURCE']
                RETURN properties(e) AS props, labels(e) AS labels, count(r) AS relation_count
                ORDER BY relation_count DESC, props.key LIMIT $limit''', v=graph_version_id, q=q, type=entity_type, limit=limit+1)
            return [dict(_source_node(r), relation_count=r['relation_count']) for r in rows[:limit]], len(rows)>limit
        rows = self._run('''MATCH (e:GraphEntity {graph_version_id: $v})
            WHERE ($type IS NULL OR $type IN labels(e))
              AND (e.entity_id = $q OR toLower(e.canonical_name) CONTAINS toLower($q)
                   OR toLower(e.aliases_json) CONTAINS toLower($q))
            OPTIONAL MATCH (e)-[r:GRAPH_RELATION {graph_version_id: $v}]-()
            WITH e, count(r) AS relation_count
            RETURN e.entity_id AS entity_id, labels(e) AS labels, e.canonical_name AS canonical_name,
                   e.aliases_json AS aliases_json, e.attributes_json AS attributes_json, relation_count
            ORDER BY relation_count DESC, e.canonical_name LIMIT $limit''',
            v=graph_version_id, q=q, type=entity_type, limit=limit + 1)
        items = [dict(_node(row), relation_count=row['relation_count']) for row in rows]
        return items[:limit], len(items) > limit

    def nodes(self, graph_version_id, entity_ids):
        if self.ready_version(graph_version_id).get('serving_scope') == SOURCE_SCOPE:
            rows = self._run('''MATCH (e {graph_version_id:$v}) WHERE e.key IN $ids
                AND (e:SourcePersonCompany OR e:SourcePersonOccurrence)
                RETURN properties(e) AS props, labels(e) AS labels''', v=graph_version_id, ids=sorted(set(entity_ids)))
            return {r['props']['key']: _source_node(r) for r in rows}
        rows = self._run('''MATCH (e:GraphEntity {graph_version_id: $v}) WHERE e.entity_id IN $ids
            RETURN e.entity_id AS entity_id, labels(e) AS labels, e.canonical_name AS canonical_name,
                   e.aliases_json AS aliases_json, e.attributes_json AS attributes_json''',
            v=graph_version_id, ids=sorted(set(entity_ids)))
        return {row['entity_id']: _node(row) for row in rows}

    def neighborhood(self, graph_version_id, entity_id, *, hops, relation_types, start, end, limit):
        """Paths are capped at limit + 1 so the caller can report truncation."""
        if self.ready_version(graph_version_id).get('serving_scope') == SOURCE_SCOPE:
            if hops not in (1, 2):
                raise ValueError('hops must be 1..2')
            # Report years are not dates of office. This projection asserts no calendar dates.
            if start or end:
                return [], False
            rows = self._run('''MATCH (v:SourcePersonGraphVersion {key:$v, status:'READY'})
                MATCH (s {graph_version_id:$v, key:$root})
                WHERE s:SourcePersonCompany OR s:SourcePersonOccurrence
                MATCH p=(s)-[rs:SOURCE_PERSON_CLAIM*1..%d]-()
                WHERE all(n IN nodes(p) WHERE n.graph_version_id=$v AND (n:SourcePersonCompany OR n:SourcePersonOccurrence))
                  AND all(r IN rs WHERE r.graph_version_id=$v AND r.source_review_status IN ['APPROVED_IN_SOURCE_REPORT','VERIFIED_EXACT_OFFICIAL_SOURCE']
                    AND r.identity_scope='SOURCE_OCCURRENCE' AND r.time_scope='SOURCE_DOCUMENT_NOT_CURRENT_OFFICE'
                    AND r.relation_type IN $allowed AND ($types IS NULL OR r.relation_type IN $types))
                RETURN [r IN rs | {subject_id:startNode(r).key, object_id:endNode(r).key, relation:properties(r)}] AS path
                ORDER BY length(p), [r IN rs | r.key] LIMIT $limit''' % hops,
                v=graph_version_id, root=entity_id, types=relation_types, allowed=sorted(SOURCE_TYPES), limit=limit+1)
            edges = {}
            for row in rows[:limit]:
                for raw in row['path']:
                    edge = _source_edge(raw)
                    edges[edge['relation_id']] = edge
            return list(edges.values()), len(rows)>limit
        paths = self.retrieval.query([entity_id], graph_version_ids=[graph_version_id],
                                     relation_types=relation_types, start=start, end=end,
                                     hops=hops, limit=limit + 1)
        truncated = len(paths) > limit
        edges = {}
        for path in paths[:limit]:
            for edge in path['relations']:
                edges.setdefault(edge['relation_id'], edge)
        return list(edges.values()), truncated

    def relation(self, graph_version_id, relation_id):
        if self.ready_version(graph_version_id).get('serving_scope') == SOURCE_SCOPE:
            rows = self._run('''MATCH (s)-[r:SOURCE_PERSON_CLAIM {graph_version_id:$v, key:$id}]->(o)
                WHERE s.graph_version_id=$v AND o.graph_version_id=$v
                  AND r.source_review_status IN ['APPROVED_IN_SOURCE_REPORT','VERIFIED_EXACT_OFFICIAL_SOURCE'] AND r.relation_type IN $allowed
                  AND r.identity_scope='SOURCE_OCCURRENCE' AND r.time_scope='SOURCE_DOCUMENT_NOT_CURRENT_OFFICE'
                RETURN s.key AS subject_id, o.key AS object_id, properties(r) AS relation''',
                v=graph_version_id, id=relation_id, allowed=sorted(SOURCE_TYPES))
            if not rows:
                return None
            edge = _source_edge(rows[0])
            return {'subject_id': edge['subject_id'], 'object_id': edge['object_id'],
                    'relation': {**edge, 'attributes_json': json.dumps(edge['attributes']),
                                 'evidence_json': json.dumps(edge['evidence'])}}
        rows = self._run('''MATCH (s:GraphEntity)-[r:GRAPH_RELATION {graph_version_id: $v, relation_id: $id}]->(o:GraphEntity)
            RETURN s.entity_id AS subject_id, o.entity_id AS object_id, properties(r) AS relation''',
            v=graph_version_id, id=relation_id)
        return dict(rows[0]) if rows else None
