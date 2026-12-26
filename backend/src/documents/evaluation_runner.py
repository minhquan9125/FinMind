"""Run the golden questions through the live chat and keep the scored results.

One run at a time. Each question uses a fresh chat session, counts as a real chat request
(tokens, traces) and is scored by evaluation_scoring, which is a reviewer's aid, not a verdict.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from starlette.concurrency import run_in_threadpool

from .evaluation_scoring import score_answer
from .research_metrics import ResearchMetrics

STALE_SECONDS = 900          # a RUNNING run with no progress for this long is treated as interrupted
QUESTION_TIMEOUT = 150.0
MAX_QUESTIONS = 40
REFUSAL_STATUSES = {'NO_DATA', 'INSUFFICIENT_EVIDENCE', 'UNSUPPORTED', 'ASK_CLARIFICATION', 'CLARIFICATION_STALLED'}
_META_SECOND_REVIEWER = '_second_reviewer'
_META_ADJUDICATION = '_adjudication'


def _now():
    return datetime.now(timezone.utc).isoformat()


def _age(iso):
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()


def _parse_json_dict(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    return {}


class EvaluationStore:
    def __init__(self, root):
        self.metrics = ResearchMetrics(root)
        if self.metrics.postgres: return
        with self.metrics.connect() as conn:
            conn.executescript('''CREATE TABLE IF NOT EXISTS eval_runs(
                id TEXT PRIMARY KEY,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,actor TEXT NOT NULL,
                status TEXT NOT NULL,total INTEGER NOT NULL,done INTEGER NOT NULL DEFAULT 0,summary TEXT NOT NULL DEFAULT '{}',
                second_reviewer TEXT DEFAULT NULL,adjudication TEXT NOT NULL DEFAULT '{}');
                CREATE TABLE IF NOT EXISTS eval_results(
                id INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT NOT NULL,position INTEGER NOT NULL,qid TEXT NOT NULL,
                data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS eval_results_run_idx ON eval_results(run_id,position);''')
            cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_runs)").fetchall()}
            if 'second_reviewer' not in cols:
                conn.execute("ALTER TABLE eval_runs ADD COLUMN second_reviewer TEXT DEFAULT NULL")
            if 'adjudication' not in cols:
                conn.execute("ALTER TABLE eval_runs ADD COLUMN adjudication TEXT NOT NULL DEFAULT '{}'")

    def _has_review_columns(self, conn) -> bool:
        if not self.metrics.postgres:
            return True
        from .admin_state import _known, database_url
        key = ('eval_review_cols', database_url())
        if key not in _known:
            rows = conn.execute(
                "SELECT attname FROM pg_catalog.pg_attribute "
                "WHERE attrelid = 'research_metrics.eval_runs'::regclass "
                "AND attnum > 0 AND NOT attisdropped "
                "AND attname IN ('second_reviewer', 'adjudication')"
            ).fetchall()
            _known[key] = {'second_reviewer', 'adjudication'} <= {r[0] for r in rows}
        return _known[key]

    # -- runs ------------------------------------------------------------------------------
    def _effective(self, row):
        run = dict(row)
        summary_obj = _parse_json_dict(run.get('summary'))
        meta_reviewer = summary_obj.pop(_META_SECOND_REVIEWER, None)
        meta_adj = summary_obj.pop(_META_ADJUDICATION, None)
        run['summary'] = summary_obj
        col_reviewer = run.get('second_reviewer')
        raw_adj = run.get('adjudication')
        col_adj = _parse_json_dict(raw_adj) if raw_adj is not None else None
        run['second_reviewer'] = col_reviewer if col_reviewer is not None else meta_reviewer
        run['adjudication'] = col_adj if col_adj else (_parse_json_dict(meta_adj) if meta_adj is not None else {})
        if run['status'] == 'RUNNING' and _age(run['updated_at']) > STALE_SECONDS:
            run['status'] = 'INTERRUPTED'
        return run

    def active(self):
        with self.metrics.connect() as conn:
            rows = conn.execute("SELECT * FROM eval_runs WHERE status='RUNNING'").fetchall()
        return next((r for r in map(self._effective, rows) if r['status'] == 'RUNNING'), None)

    def create(self, actor, total, *, second_reviewer=None, evaluation=None):
        if second_reviewer is not None and str(second_reviewer).strip() == str(actor).strip():
            raise ValueError('SECOND_REVIEWER_MUST_BE_INDEPENDENT')
        ident = str(uuid.uuid4())
        now = _now()
        with self.metrics.connect() as conn:
            if isinstance(conn, sqlite3.Connection):
                conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT * FROM eval_runs WHERE status='RUNNING'").fetchall()
            if any(self._effective(row)['status'] == 'RUNNING' for row in rows):
                raise ValueError('EVALUATION_ALREADY_RUNNING')
            if self._has_review_columns(conn):
                conn.execute(
                    'INSERT INTO eval_runs(id,created_at,updated_at,actor,status,total,second_reviewer) VALUES(?,?,?,?,?,?,?)',
                    (ident, now, now, actor, 'RUNNING', total, second_reviewer),
                )
            elif second_reviewer is not None:
                conn.execute(
                    'INSERT INTO eval_runs(id,created_at,updated_at,actor,status,total,summary) VALUES(?,?,?,?,?,?,?)',
                    (ident, now, now, actor, 'RUNNING', total, json.dumps({_META_SECOND_REVIEWER: second_reviewer})),
                )
            else:
                conn.execute(
                    'INSERT INTO eval_runs(id,created_at,updated_at,actor,status,total) VALUES(?,?,?,?,?,?)',
                    (ident, now, now, actor, 'RUNNING', total),
                )
            if evaluation is not None:
                row = conn.execute('SELECT summary FROM eval_runs WHERE id=?', (ident,)).fetchone()
                summary = _parse_json_dict(row['summary'])
                summary['evaluation'] = evaluation
                conn.execute('UPDATE eval_runs SET summary=? WHERE id=?', (json.dumps(summary), ident))
        return ident

    def update(self, ident, **fields):
        allowed = {'status', 'done', 'summary', 'second_reviewer', 'adjudication'}
        assert set(fields) <= allowed
        if not fields:
            return
        with self.metrics.connect() as conn:
            has_cols = self._has_review_columns(conn)
            need_row = (
                ('second_reviewer' in fields and fields['second_reviewer'] is not None)
                or (not has_cols and bool({'summary', 'second_reviewer', 'adjudication'} & set(fields)))
            )
            row = conn.execute('SELECT actor, summary FROM eval_runs WHERE id=?', (ident,)).fetchone() if need_row else None
            if need_row and not row:
                raise ValueError('EVALUATION_NOT_FOUND')
            if 'second_reviewer' in fields and fields['second_reviewer'] is not None:
                if str(fields['second_reviewer']).strip() == str(row['actor']).strip():
                    raise ValueError('SECOND_REVIEWER_MUST_BE_INDEPENDENT')
            if has_cols:
                values = {k: (json.dumps(v) if k in ('summary', 'adjudication') else v) for k, v in fields.items()}
            else:
                values = {k: v for k, v in fields.items() if k in ('status', 'done')}
                if {'summary', 'second_reviewer', 'adjudication'} & set(fields):
                    existing = _parse_json_dict(row['summary'])
                    prev_reviewer = existing.pop(_META_SECOND_REVIEWER, None)
                    prev_adj = existing.pop(_META_ADJUDICATION, None)
                    merged = dict(fields['summary']) if 'summary' in fields else existing
                    merged.pop(_META_SECOND_REVIEWER, None)
                    merged.pop(_META_ADJUDICATION, None)
                    reviewer = fields['second_reviewer'] if 'second_reviewer' in fields else prev_reviewer
                    adj = fields['adjudication'] if 'adjudication' in fields else prev_adj
                    if reviewer is not None:
                        merged[_META_SECOND_REVIEWER] = reviewer
                    if adj:
                        merged[_META_ADJUDICATION] = adj
                    values['summary'] = json.dumps(merged)
            conn.execute(
                'UPDATE eval_runs SET updated_at=?,' + ','.join(f'{k}=?' for k in values) + ' WHERE id=?',
                (_now(), *values.values(), ident),
            )

    def assign_second_reviewer(self, ident, reviewer, adjudication=None):
        if not reviewer or not str(reviewer).strip():
            raise ValueError('SECOND_REVIEWER_REQUIRED')
        self.update(ident, second_reviewer=str(reviewer).strip(), adjudication=adjudication or {})
        return self.get(ident)

    def status(self, ident):
        with self.metrics.connect() as conn:
            row = conn.execute('SELECT * FROM eval_runs WHERE id=?', (ident,)).fetchone()
        return self._effective(row)['status'] if row else None

    def interrupt(self, ident):
        with self.metrics.connect() as conn:
            row = conn.execute('SELECT status FROM eval_runs WHERE id=?', (ident,)).fetchone()
            if not row: raise ValueError('EVALUATION_NOT_FOUND')
            if row['status'] != 'RUNNING': raise ValueError('EVALUATION_NOT_RUNNING')
            conn.execute("UPDATE eval_runs SET status='INTERRUPTED',updated_at=? WHERE id=?", (_now(), ident))

    def add_result(self, ident, position, qid, data):
        with self.metrics.connect() as conn:
            conn.execute('INSERT INTO eval_results(run_id,position,qid,data) VALUES(?,?,?,?)',
                         (ident, position, qid, json.dumps(data, ensure_ascii=False)))

    def list(self, limit=20):
        with self.metrics.connect() as conn:
            rows = conn.execute('SELECT * FROM eval_runs ORDER BY created_at DESC LIMIT ?', (limit,)).fetchall()
        return [self._effective(r) for r in rows]

    def get(self, ident):
        with self.metrics.connect() as conn:
            row = conn.execute('SELECT * FROM eval_runs WHERE id=?', (ident,)).fetchone()
            results = conn.execute('SELECT qid,data FROM eval_results WHERE run_id=? ORDER BY position', (ident,)).fetchall()
        if not row: return None
        return {**self._effective(row), 'results': [{'qid': r['qid'], **json.loads(r['data'])} for r in results]}


def summarize(results):
    """Counts by level, mean score of the scored ones, latency and how many answers had sources."""
    levels = {}
    for r in results: levels[r['level']] = levels.get(r['level'], 0) + 1
    scored = [r['score'] for r in results if r.get('score') is not None]
    latencies = [r['latency_ms'] for r in results if r.get('latency_ms') is not None]
    return {'total': len(results), 'levels': levels,
            'mean_score': round(sum(scored) / len(scored), 3) if scored else None,
            'mean_latency_ms': round(sum(latencies) / len(latencies)) if latencies else None,
            'with_sources': sum(1 for r in results if r.get('citations')),
            'verified_questions': sum(1 for r in results if r.get('verified'))}


def _answer_text(result):
    """What the user reads: the same rendering the chat uses, so a run shows the real reply."""
    from ..retrieval_orchestration.live_research import render_live_response
    try:
        return render_live_response(result) or ''
    except Exception:
        answer = result.get('answering') or {}
        return answer.get('draft') or result.get('message') or ''


def score_holdout(expected_behavior, status, reason, text, answer):
    expected = expected_behavior.rstrip('.')
    if expected == 'Hỏi lại':
        success = status == 'ASK_CLARIFICATION'
    elif expected == 'Báo ngoài phạm vi':
        success = status in ('OUT_OF_SCOPE', 'UNSUPPORTED') or reason == 'COMPANY_NOT_IN_CORPUS'
    elif expected == 'Báo thiếu bằng chứng':
        success = status in ('NO_DATA', 'INSUFFICIENT_EVIDENCE')
    else:
        return score_answer(answer, text, refused=status in REFUSAL_STATUSES)
    return {'score': float(success), 'level': 'PASS' if success else 'FAIL',
            'matched': int(success), 'total': 1, 'facts': []}


async def run_evaluation(store, engine, ident, items, *, timeout=QUESTION_TIMEOUT, evaluation=None):
    """Ask each question in turn. Never raises: a failing question is recorded and the run goes on."""
    collected = []
    final = 'COMPLETED'
    try:
        for position, item in enumerate(items, 1):
            if await run_in_threadpool(store.status, ident) != 'RUNNING':
                final = 'INTERRUPTED'
                break
            started = time.perf_counter()
            row = {'question': item['question'], 'expected': item['expected'], 'category': item.get('category'),
                   'verified': bool(item.get('verified'))}
            if evaluation is not None:
                from ..core.usage_tracking import generation_calls, new_stages, request_stages
                calls = []
                usage_token = generation_calls.set(calls)
                stage_token = request_stages.set(new_stages())
                row.update(mode=evaluation['mode'], expected_behavior=item['expected_behavior'],
                           expected_source=item['source'], provider_usage=calls)
            try:
                result = await asyncio.wait_for(engine.answer(item['question'], f"eval-{ident[:8]}-{item['id']}"), timeout)
                answering = result.get('answering') or {}
                status = answering.get('status') if answering.get('status') not in (None, 'SKIPPED') else result.get('status')
                text = _answer_text(result)
                refused = status in REFUSAL_STATUSES
                row.update(answer=text, status=status, reason_code=answering.get('reason_code') or result.get('reason_code'),
                           route=(result.get('hybrid_router') or {}).get('route'),
                           citations=len(answering.get('citations') or []), error=None,
                           **score_answer(item['expected'], text, refused=refused))
                if evaluation is not None:
                    row.update(query_id=result.get('query_id'), channels=(result.get('evaluation') or {}).get('channels', {}),
                               retrieval_steps=(result.get('evaluation') or {}).get('steps', []),
                               model_manifest=answering.get('manifest'), verification=answering.get('verification'),
                               citation_details=answering.get('citations') or [])
                    if status == 'SYSTEM_UNAVAILABLE':
                        row.update(score=None, level='ERROR', error=row['reason_code'])
                    else:
                        row.update(score_holdout(item['expected_behavior'], status, row['reason_code'], text, item['expected']))
            except asyncio.TimeoutError:
                row.update(answer='', status='TIMEOUT', reason_code=None, route=None, citations=0, error='TIMEOUT',
                           **{'score': 0.0, 'level': 'ERROR', 'matched': 0, 'total': 0, 'facts': []})
            except Exception as exc:
                row.update(answer='', status='ERROR', reason_code=getattr(exc, 'code', None), route=None, citations=0, error=type(exc).__name__,
                           **{'score': 0.0, 'level': 'ERROR', 'matched': 0, 'total': 0, 'facts': []})
            finally:
                if evaluation is not None:
                    generation_calls.reset(usage_token)
                    request_stages.reset(stage_token)
            if evaluation is not None and row['level'] == 'ERROR':
                row['score'] = None
            row['latency_ms'] = round((time.perf_counter() - started) * 1000)
            collected.append(row)
            await run_in_threadpool(store.add_result, ident, position, item['id'], row)
            await run_in_threadpool(lambda p=position: store.update(ident, done=p))
            if evaluation is not None and (row['reason_code'] == 'RATE_LIMITED'
                    or str(row['reason_code']).startswith('EVALUATION_PROVIDER_')):
                final = 'INTERRUPTED'
                break
    except Exception:
        final = 'FAILED'
    finally:
        try:
            current = await run_in_threadpool(store.status, ident)
            summary = summarize(collected)
            if evaluation is not None:
                summary['evaluation'] = evaluation
            await run_in_threadpool(
                lambda: store.update(ident, status=current if current == 'INTERRUPTED' else final, summary=summary))
        except Exception:
            pass
    return collected
