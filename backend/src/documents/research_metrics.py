"""Shared LIVE chat statistics with optional authenticated user/conversation links."""
import asyncio
import json
import logging
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import contextmanager
from contextvars import ContextVar

from starlette.concurrency import run_in_threadpool

from ..core.usage_tracking import generation_calls, new_stages, request_stages

VN = timezone(timedelta(hours=7))
request_owner = ContextVar('research_request_owner', default=(None, None))


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def outcome(result):
    answer = result.get('answering') or {}
    status = answer.get('status') if answer.get('status') != 'SKIPPED' else result.get('status')
    status = status or result.get('status')
    if status == 'DRAFT_READY': return 'SUCCESS'
    if status in {'NO_DATA', 'INSUFFICIENT_EVIDENCE'}: return 'INSUFFICIENT_EVIDENCE'
    if status in {'SYSTEM_UNAVAILABLE', 'BUDGET_EXCEEDED'}: return 'ERROR'
    if status in {'ASK_CLARIFICATION', 'CLARIFY', 'CLARIFICATION_REQUIRED'}: return 'CLARIFICATION'
    return 'OTHER'


def corpus_version(pack):
    """Corpus of the evidence; a price/report/news bundle carries it on its document pack."""
    for child in (pack, *(pack.get('evidence_packs') or [])):
        if isinstance(child, dict) and child.get('corpus_version_id'):
            return child['corpus_version_id']
    return None


GROUNDING_CHECKS = ('citation_binding', 'extractive_claim_check', 'support_quote_check', 'numeric_source_check')
B3_COMPONENTS = ('b3_evidence_gate', 'b3_answer_verification')


def observed_details(result):
    """Measured routing/grounding facts of one request. Only what the pipeline really reported:
    no values are inferred, and the B3 gate/verifier are reported as off when the manifest says so."""
    answer = result.get('answering') or {}
    manifest = answer.get('manifest') or {}
    components = manifest.get('components') or {}
    router = result.get('hybrid_router') or {}
    evidence_types = {}
    for item in (result.get('evidence_pack') or {}).get('items') or []:
        kind = item.get('source_type') if isinstance(item, dict) else None
        evidence_types[kind or 'UNKNOWN'] = evidence_types.get(kind or 'UNKNOWN', 0) + 1
    events = [e.get('event') for e in (answer.get('trace') or []) if isinstance(e, dict) and isinstance(e.get('event'), str)][:30]
    rejection = next((e.get('reason_code') for e in (answer.get('trace') or [])
                      if isinstance(e, dict) and e.get('event') == 'draft_bound_to_source_row'), None)
    return {
        'router': {'route': router.get('route') if isinstance(router.get('route'), str) else None,
                   'adapters': [t.get('adapter') for t in router.get('tasks', []) if isinstance(t, dict) and isinstance(t.get('adapter'), str)][:10],
                   'graph_calls': router.get('graph_calls') if type(router.get('graph_calls')) is int else None,
                   'vector_calls': router.get('vector_calls') if type(router.get('vector_calls')) is int else None} if router else None,
        'evidence_types': evidence_types,
        'grounding': {'status': answer.get('status'), 'reason_code': answer.get('reason_code'),
                      'citations': len(answer.get('citations') or []), 'response_mode': manifest.get('response_mode'),
                      'checks': {k: components[k] for k in GROUNDING_CHECKS if type(components.get(k)) is bool},
                      'draft_rejected_reason': rejection, 'events': events} if answer else None,
        'b3': {k: components[k] for k in B3_COMPONENTS if type(components.get(k)) is bool},
        # 07.2: which intent was used and whether Gemini was asked (source=GEMINI is the fallback call).
        'intent': {k: v for k, v in result['intent'].items()
                   if k in ('label', 'decision', 'source', 'applied', 'reason') and type(v) in (str, bool)}
                  if isinstance(result.get('intent'), dict) else None,
    }


class ResearchMetrics:
    def __init__(self, root):
        from .admin_state import postgres_enabled
        self.postgres = postgres_enabled()
        self.path = Path(root) / 'research-metrics.sqlite'
        if self.postgres:
            from .admin_state import once
            def start_tracking():
                with self.connect() as conn:
                    conn.execute("INSERT OR IGNORE INTO metadata VALUES('tracking_started_at',?)", (utc_now(),))
            once('tracking', start_tracking)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript('''CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS requests(
                    id TEXT PRIMARY KEY,created_at TEXT NOT NULL,duration_ms INTEGER NOT NULL,
                    outcome TEXT NOT NULL,companies TEXT NOT NULL,response_mode TEXT,
                    calls TEXT NOT NULL,known_input INTEGER NOT NULL,known_output INTEGER NOT NULL,
                    known_total INTEGER NOT NULL,unknown_calls INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS requests_created_at_idx ON requests(created_at);''')
            conn.execute("INSERT OR IGNORE INTO metadata VALUES('tracking_started_at',?)", (utc_now(),))
            if 'details' not in {r[1] for r in conn.execute('PRAGMA table_info(requests)')}:
                conn.execute("ALTER TABLE requests ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")
            for name in ('user_id', 'conversation_id'):
                if name not in {r[1] for r in conn.execute('PRAGMA table_info(requests)')}:
                    conn.execute(f'ALTER TABLE requests ADD COLUMN {name} TEXT')

    @contextmanager
    def connect(self):
        if self.postgres:
            from .admin_state import connect
            with connect('research_metrics') as conn: yield conn
            return
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def record(self, ident, created_at, duration_ms, result, calls, *, failed=False, question=None,
               user_id=None, conversation_id=None, stages=None):
        answer = result.get('answering') or {}
        # User question and source identifiers only: never the model prompt,
        # retrieved source text, generated answer, keys or raw exceptions.
        totals = [sum(c['usage'][k] for c in calls if c.get('usage') is not None)
                  for k in ('input_tokens', 'output_tokens', 'total_tokens')]
        unknown = sum(c.get('usage') is None for c in calls)
        with self.connect() as conn:
            pack=result.get('evidence_pack') or {}
            sources=[]
            from urllib.parse import urlsplit
            for cite in (answer.get('citations') or [])[:100]:
                url=cite.get('source_url') or (cite.get('locator') or {}).get('url')
                try:
                    parsed=urlsplit(url or '')
                    if parsed.scheme!='https' or parsed.username or parsed.password:url=None
                except ValueError:url=None
                sources.append({**{k:cite.get(k) for k in ('source_id','chunk_id','source_type','title')},'url':url})
            details={'question':question[:4000] if isinstance(question,str) else None,
                'reason_code':answer.get('reason_code') or result.get('reason_code'),
                'answer_status':answer.get('status'),'retrieval_backend':result.get('retrieval_backend'),
                'policy_version':(answer.get('manifest') or {}).get('config_version'),
                'corpus_version_id':corpus_version(pack) or (result.get('scope') or {}).get('_admin_news_corpus'),
                'evidence_count':len(pack.get('items') or []),'sources':sources,
                'timings':{k:v for k,v in (result.get('timings') or {}).items() if k in ('retrieval_seconds','answer_seconds','total_seconds') and type(v) in (int,float)},
                'components':{k:v for k,v in (answer.get('manifest') or {}).get('components',{}).items() if type(v) is bool}}
            details.update(observed_details(result))
            if stages is not None:
                measured = {f'{name}_seconds': round(value, 3) for name, value in stages['seconds'].items()}
                details['timings'] = {**measured, **details['timings']}
                details['retrieval_calls'] = {name: stages['counts'].get(name, 0) for name in ('graph', 'vector')}
            path = result.get('b1_decision')
            details['path'] = path if isinstance(path, str) else None
            conn.execute('INSERT OR IGNORE INTO requests(id,created_at,duration_ms,outcome,companies,response_mode,calls,known_input,known_output,known_total,unknown_calls,details,user_id,conversation_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (ident, created_at, duration_ms, 'ERROR' if failed else outcome(result),
                 json.dumps((result.get('scope') or {}).get('companies', [])),
                 (answer.get('manifest') or {}).get('response_mode') or answer.get('reason_code'),
                 json.dumps(calls), *totals, unknown,json.dumps(details),user_id,conversation_id))
        from .api_budget import budget_changed
        budget_changed()

    def summary(self, at=None):
        at = (at or datetime.now(timezone.utc)).astimezone(VN)
        start = at.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        end = start + timedelta(days=1)
        with self.connect() as conn:
            counts = {r[0]: r[1] for r in conn.execute('''SELECT outcome,count(*) FROM requests
                WHERE created_at>=? AND created_at<? GROUP BY outcome''', (start.isoformat(), end.isoformat()))}
            usage = conn.execute('''SELECT coalesce(sum(known_input),0),coalesce(sum(known_output),0),
                coalesce(sum(known_total),0),coalesce(sum(unknown_calls),0) FROM requests
                WHERE created_at>=? AND created_at<?''', (start.isoformat(), end.isoformat())).fetchone()
            tracking = conn.execute("SELECT value FROM metadata WHERE key='tracking_started_at'").fetchone()[0]
            models = [dict(r) for r in conn.execute('''SELECT json_extract(j.value,'$.model') AS model,
                count(*) AS calls,
                sum(CASE WHEN json_extract(j.value,'$.usage') IS NULL THEN 1 ELSE 0 END) AS unknown_calls,
                coalesce(sum(json_extract(j.value,'$.usage.input_tokens')),0) AS input_tokens,
                coalesce(sum(json_extract(j.value,'$.usage.output_tokens')),0) AS output_tokens,
                coalesce(sum(json_extract(j.value,'$.usage.total_tokens')),0) AS total_tokens
                FROM requests r,json_each(r.calls) j WHERE created_at>=? AND created_at<?
                GROUP BY json_extract(j.value,'$.model') ORDER BY model''', (start.isoformat(),end.isoformat()))]
        return {'status':'available','date':at.date().isoformat(),'timezone':'Asia/Ho_Chi_Minh',
                'tracking_started_at':tracking,'total':sum(counts.values()),'outcomes':counts,
                'input_tokens':usage[0],'output_tokens':usage[1],'total_tokens':usage[2],
                'unknown_calls':usage[3], 'models':models, 'scope':'LIVE_WEB_CHAT_PROVIDER_GENERATION',
                'recent':self.list(limit=5)['items'], 'pipeline':self.rollup(start,end)}

    def rollup(self, start, end):
        """Today's routing and grounding counts, from the per-request details only."""
        with self.connect() as conn:
            rows = conn.execute('SELECT details FROM requests WHERE created_at>=? AND created_at<? ORDER BY created_at DESC',
                                (start.isoformat(), end.isoformat())).fetchall()
        routes, graph_calls, vector_calls, with_answer, rejected, observed, b3 = {}, 0, 0, 0, 0, 0, {}
        for (raw,) in rows:
            try: detail = json.loads(raw)
            except ValueError: continue
            router, grounding = detail.get('router') or {}, detail.get('grounding') or {}
            if router or grounding: observed += 1
            b3 = b3 or detail.get('b3') or {}
            if router.get('route'): routes[router['route']] = routes.get(router['route'], 0) + 1
            graph_calls += router.get('graph_calls') or 0
            vector_calls += router.get('vector_calls') or 0
            with_answer += grounding.get('status') == 'DRAFT_READY'
            rejected += bool(grounding.get('draft_rejected_reason'))
        return {'requests_observed': observed, 'routes': routes, 'graph_calls': graph_calls, 'vector_calls': vector_calls,
                'grounded_answers': with_answer, 'drafts_rejected_by_source_check': rejected, 'b3': b3}

    def list(self, offset=0, limit=30, *, outcome_filter=None, company=None, day=None,
             user_id=None, conversation_id=None):
        where=[];args=[]
        if outcome_filter:where.append('outcome=?');args.append(outcome_filter)
        if company:where.append('EXISTS(SELECT 1 FROM json_each(requests.companies) WHERE value=?)');args.append(company)
        for name, value in (('user_id',user_id), ('conversation_id',conversation_id)):
            if value:where.append(name+'=?');args.append(str(value))
        if day:
            start=datetime.fromisoformat(day).replace(tzinfo=VN).astimezone(timezone.utc)
            where.extend(['created_at>=?','created_at<?']);args.extend([start.isoformat(),(start+timedelta(days=1)).isoformat()])
        clause=' WHERE '+' AND '.join(where) if where else ''
        with self.connect() as conn:
            total = conn.execute('SELECT count(*) FROM requests'+clause,args).fetchone()[0]
            rows = conn.execute(self.select_sql()+clause+' ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?',
                                (*args,limit, offset)).fetchall()
        return {'total':total,'offset':offset,'limit':limit,
                'items':[self.decode(r) for r in rows]}

    @staticmethod
    def decode(row):
        return {**dict(row),'companies':json.loads(row['companies']),'calls':json.loads(row['calls']),'details':json.loads(row['details'])}

    def select_sql(self):
        if not self.postgres:return 'SELECT * FROM requests'
        return '''SELECT requests.*,
            (SELECT full_name FROM public.users u WHERE u.user_id=requests.user_id) AS user_name,
            (SELECT email FROM public.users u WHERE u.user_id=requests.user_id) AS user_email FROM requests'''

    def detail(self,ident):
        with self.connect() as conn:row=conn.execute(self.select_sql()+' WHERE id=?',(ident,)).fetchone()
        return self.decode(row) if row else None


class ObservedResearch:
    def __init__(self, engine, metrics, *, background=False):
        # background=True: the answer is returned without waiting for the metrics write (a DB
        # round trip); the write still runs, off the event loop, and its failure is only logged.
        self.engine, self.metrics, self.background = engine, metrics, background

    def __getattr__(self, key):
        return getattr(self.engine, key)

    async def answer(self, *args, **kwargs):
        calls = []
        stages = new_stages()
        token, stage_token = generation_calls.set(calls), request_stages.set(stages)
        ident, created, started = str(uuid.uuid4()), utc_now(), time.perf_counter()
        result, failed = {}, True
        owner, conversation = request_owner.get()
        try:
            result = await self.engine.answer(*args, **kwargs)
            failed = False
            return result
        finally:
            generation_calls.reset(token)
            request_stages.reset(stage_token)
            elapsed = round((time.perf_counter() - started) * 1000)
            stage_summary = ' '.join(
                f'{name}_ms={round(val * 1000)}' for name, val in sorted(stages['seconds'].items())
            )
            logging.getLogger('uvicorn.error').info(
                'research_answer_timing total_ms=%d outcome=%s%s',
                elapsed,
                'ERROR' if failed else outcome(result),
                (' ' + stage_summary) if stage_summary else '',
            )
            write = lambda: self.metrics.record(ident, created, elapsed, result, calls, failed=failed,
                question=args[0] if args else kwargs.get('question'),user_id=owner,conversation_id=conversation,stages=stages)
            if getattr(self, 'background', False):
                _record_in_background(write)
            else:
                try:
                    await run_in_threadpool(write)
                except Exception:
                    logging.getLogger(__name__).warning('research_metrics_write_failed')


_PENDING_WRITES = set()


def _record_in_background(write):
    """Run one metrics write on the default executor; keep a reference until it finishes."""
    def safe():
        try:
            write()
        except Exception:
            logging.getLogger(__name__).warning('research_metrics_write_failed')
    future = asyncio.get_running_loop().run_in_executor(None, safe)
    _PENDING_WRITES.add(future)
    future.add_done_callback(_PENDING_WRITES.discard)
