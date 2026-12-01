"""Request-local provider usage. Reservations and token estimates are never billing usage."""
from contextlib import asynccontextmanager
from contextvars import ContextVar
import time

generation_calls = ContextVar('generation_calls', default=None)
# {'seconds': {name: float}, 'counts': {name: int}, 'open': {name: [depth, started]}} of the current chat request.
request_stages = ContextVar('request_stages', default=None)


def new_stages():
    return {'seconds': {}, 'counts': {}, 'open': {}}


@asynccontextmanager
async def stage(name, count=None):
    """Measure wall time of one step (nested or concurrent parts of the same step count once)."""
    stages = request_stages.get()
    if stages is None:
        yield
        return
    if count:
        stages['counts'][count] = stages['counts'].get(count, 0) + 1
    running = stages['open'].setdefault(name, [0, 0.0])
    if running[0] == 0:
        running[1] = time.perf_counter()
    running[0] += 1
    try:
        yield
    finally:
        running[0] -= 1
        if running[0] == 0:
            stages['seconds'][name] = stages['seconds'].get(name, 0.0) + time.perf_counter() - running[1]


def begin_generation(model):
    calls = generation_calls.get()
    if calls is None:
        return None
    call = {'model': model, 'usage': None}
    calls.append(call)
    return call


def capture_usage(call, metadata):
    if call is None or not isinstance(metadata, dict):
        return
    values = [metadata.get(k) for k in ('promptTokenCount', 'candidatesTokenCount', 'totalTokenCount')]
    if all(type(v) is int and v >= 0 for v in values) and values[2] >= values[0] + values[1]:
        call['usage'] = dict(zip(('input_tokens', 'output_tokens', 'total_tokens'), values))
