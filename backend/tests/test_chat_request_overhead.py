"""Chat request overhead added 2026-11-30: limits refreshed off the event loop, metrics written in the background.

Every store here is an in-memory fake: these tests never open the admin database in any backend mode.
"""
import asyncio
import threading
import time
from dataclasses import replace

import pytest

from src.b1_answering.core.policy import Limits
from src.documents import limit_overrides as lo
from src.documents.limit_overrides import BackgroundLimits, limits_changed
from src.documents.research_metrics import ObservedResearch


@pytest.fixture
def store(monkeypatch):
    """Saved overrides live in this dict; effective_limits reads it instead of any database."""
    saved = {'values': {}, 'gate': None, 'reads': 0}

    def effective(root, base=None):
        saved['reads'] += 1
        if saved['gate'] is not None:
            saved['gate'].wait(5)
        return replace(base or Limits.load(), **saved['values'])
    monkeypatch.setattr(lo, 'effective_limits', effective)
    return saved


def test_first_read_is_synchronous(store, tmp_path):
    store['values'] = {'max_generation_calls': 4}
    assert BackgroundLimits(tmp_path, ttl=60, clock=lambda: 0.0)().max_generation_calls == 4


def test_fresh_value_is_not_reread(store, tmp_path):
    cached = BackgroundLimits(tmp_path, ttl=60, clock=lambda: 10.0)
    cached(); cached(); cached()
    assert store['reads'] == 1


def test_stale_value_is_served_while_a_thread_refreshes(store, tmp_path):
    clock = [0.0]
    cached = BackgroundLimits(tmp_path, ttl=60, clock=lambda: clock[0])
    default = cached().max_generation_calls
    store['values'] = {'max_generation_calls': 3}
    store['gate'] = threading.Event()
    clock[0] = 61.0
    started = time.perf_counter()
    assert cached().max_generation_calls == default            # no wait on the store
    assert cached().max_generation_calls == default            # one refresh at a time
    assert time.perf_counter() - started < 1
    store['gate'].set()
    for _ in range(250):
        if cached().max_generation_calls == 3:
            break
        time.sleep(0.02)
    assert cached().max_generation_calls == 3
    assert store['reads'] == 2


def test_admin_save_in_this_process_applies_from_the_next_question(store, tmp_path):
    cached = BackgroundLimits(tmp_path, ttl=600, clock=lambda: 0.0)
    default = cached().max_generation_calls
    store['values'] = {'max_generation_calls': 2}
    assert cached().max_generation_calls == default            # within ttl, no signal yet
    limits_changed()
    assert cached().max_generation_calls == 2


def test_refresh_started_before_an_admin_save_does_not_overwrite_it(store, tmp_path):
    clock = [0.0]
    cached = BackgroundLimits(tmp_path, ttl=60, clock=lambda: clock[0])
    cached()
    store['gate'] = threading.Event()
    clock[0] = 61.0
    cached()                                                   # background read of the old value starts
    store['values'] = {'max_generation_calls': 2}
    limits_changed()
    gate, store['gate'] = store['gate'], None
    assert cached().max_generation_calls == 2                  # synchronous read after the save
    gate.set()
    time.sleep(0.2)
    assert cached().max_generation_calls == 2


class _Recorder:
    def __init__(self, delay=0.0, fail=False):
        self.rows, self.delay, self.fail = [], delay, fail

    def record(self, *args, **kwargs):
        time.sleep(self.delay)
        if self.fail:
            raise RuntimeError('private-connection-string')
        self.rows.append((args, kwargs))


async def _drain():
    from src.documents.research_metrics import _PENDING_WRITES
    await asyncio.gather(*list(_PENDING_WRITES))


def test_background_metrics_do_not_delay_the_answer_and_still_write():
    class Engine:
        async def answer(self, question): return {'status': 'NO_DATA'}
    metrics = _Recorder(delay=0.5)

    async def run():
        started = time.perf_counter()
        assert await ObservedResearch(Engine(), metrics, background=True).answer('câu hỏi') == {'status': 'NO_DATA'}
        elapsed = time.perf_counter() - started
        await _drain()
        return elapsed
    assert asyncio.run(run()) < 0.4
    assert len(metrics.rows) == 1 and metrics.rows[0][1]['question'] == 'câu hỏi'


def test_background_metrics_failure_is_only_logged():
    class Engine:
        async def answer(self): return {'status': 'NO_DATA'}

    async def run():
        result = await ObservedResearch(Engine(), _Recorder(fail=True), background=True).answer()
        await _drain()
        return result
    assert asyncio.run(run()) == {'status': 'NO_DATA'}


def test_default_mode_still_waits_for_the_write():
    class Engine:
        async def answer(self): return {'status': 'NO_DATA'}
    metrics = _Recorder()
    asyncio.run(ObservedResearch(Engine(), metrics).answer())
    assert len(metrics.rows) == 1
