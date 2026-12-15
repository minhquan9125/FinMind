"""Bounded failover with one budget reservation per generation attempt."""
import asyncio
import time

from .gemini import GeminiError
from ..core.policy import PolicyError

RETRYABLE = {'GEMINI_TIMEOUT', 'GEMINI_UNAVAILABLE', 'RATE_LIMITED', 'MISSING_API_KEY'}


class FailoverProvider:
    def __init__(self, primary, fallback, *, primary_timeout=30, fallback_allowed=None):
        self.primary, self.fallback, self.primary_timeout = primary, fallback, primary_timeout
        self.fallback_allowed = fallback_allowed
        self.delegate = primary
        self._limits = fallback.limits

    @property
    def limits(self): return self._limits

    @limits.setter
    def limits(self, value):
        self._limits = value
        self.fallback.limits = value
        if self.primary is not None: self.primary.limits = value

    # Short intent-classification calls retain their independent timeout and never
    # spend a second generation budget on provider failover.
    async def count_tokens(self, request):
        if self.primary is None: raise GeminiError('MISSING_API_KEY')
        return await self.primary.count_tokens(request)

    async def generate(self, request):
        if self.primary is None: raise GeminiError('MISSING_API_KEY')
        return await self.primary.generate(request)


async def generate_budgeted(provider, request, budget, trace, *, precount_tokens: bool = True):
    deadline = time.monotonic() + budget.limits.read_timeout_seconds

    async def attempt(selected, until, name):
        async def bounded(factory):
            remaining = until - time.monotonic()
            if remaining <= 0: raise TimeoutError()
            return await asyncio.wait_for(factory(), remaining)
        ticket = None
        try:
            if selected is None: raise GeminiError('MISSING_API_KEY')
            if precount_tokens or len(repr(request)) > int(budget.limits.max_input_tokens * 2):
                tokens = await bounded(lambda: selected.count_tokens(request))
            else:
                tokens = max(256, min(budget.limits.max_input_tokens, (len(repr(request)) * 2) // 3 + 256))
            ticket = budget.reserve(tokens)
            trace.append({'event': 'generation_reserved', 'input_tokens': tokens, 'provider': name})
            generated = await bounded(lambda: selected.generate(request))
        except BaseException as exc:
            if ticket is not None:
                try: budget.settle(ticket, None)
                except PolicyError: pass
            if isinstance(exc, TimeoutError):
                raise GeminiError('OPENAI_TIMEOUT' if name == 'openai' else 'GEMINI_TIMEOUT') from None
            raise
        if not isinstance(generated, dict):
            try: budget.settle(ticket, None)
            except PolicyError: pass
            raise GeminiError('INVALID_OPENAI_RESPONSE' if name == 'openai' else 'INVALID_GEMINI_RESPONSE')
        budget.settle(ticket, generated.get('usage'))
        return generated

    if not isinstance(provider, FailoverProvider):
        return await attempt(provider, deadline, 'gemini')
    # Do not cut the primary short when fallback has no enabled key or is disallowed by budget policy.
    available = provider.fallback.available() and (provider.fallback_allowed is None or provider.fallback_allowed())
    primary_deadline = min(deadline, time.monotonic() + provider.primary_timeout) if available else deadline
    try:
        result = await attempt(provider.primary, primary_deadline, 'gemini')
        result['provider'] = 'gemini'
        return result
    except GeminiError as exc:
        if exc.code not in RETRYABLE or not available: raise
        trace.append({'event': 'provider_failover', 'from': 'gemini', 'to': 'openai', 'reason_code': exc.code})
        return await attempt(provider.fallback, deadline, 'openai')
