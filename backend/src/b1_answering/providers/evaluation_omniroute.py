"""Pinned OmniRoute provider for the H80 study. Ordinary chat keeps its own provider."""
import asyncio
import json
import time

import httpx

from ...core.usage_tracking import begin_generation, capture_usage
from .gemini import GeminiError, MAX_RESPONSE_BYTES
from .openai import unique_pairs

ROUTE = 'github/gpt-4.1-2025-04-14'
ENDPOINT = 'http://127.0.0.1:20128/v1/chat/completions'


class EvaluationOmniRoute:
    def __init__(self, limits, key, *, interval, transport=None):
        self.limits = limits
        self._key = key
        self._interval = interval
        self._transport = transport
        self._next_request = 0.0

    def _messages(self, request):
        config = request['generationConfig']
        schema = config.get('responseJsonSchema') or config.get('responseSchema')
        instructions = '\n'.join(p['text'] for p in request['systemInstruction']['parts'])
        messages = [{'role': 'system', 'content': instructions + '\nReturn a JSON object matching this JSON schema: '
                     + json.dumps(schema, ensure_ascii=False, separators=(',', ':'))}]
        for part in request['contents']:
            messages.append({'role': 'assistant' if part.get('role') == 'model' else 'user',
                             'content': '\n'.join(p['text'] for p in part['parts'])})
        return messages

    async def count_tokens(self, request):
        # Byte count is a conservative upper bound for the text-token budget.
        return 256 + sum(16 + len(msg['content'].encode('utf-8')) for msg in self._messages(request))

    async def generate(self, request):
        delay = max(0.0, self._next_request - time.monotonic())
        if delay:
            await asyncio.sleep(delay)
        self._next_request = time.monotonic() + self._interval
        call = begin_generation(ROUTE)
        headers = {'Authorization': f'Bearer {self._key}'} if self._key else {}
        body = {'model': ROUTE, 'messages': self._messages(request), 'temperature': 0,
                'max_tokens': request['generationConfig']['maxOutputTokens'],
                'stream': False, 'response_format': {'type': 'json_object'}}
        try:
            async with httpx.AsyncClient(transport=self._transport, trust_env=False,
                    timeout=self.limits.read_timeout_seconds, follow_redirects=False) as client:
                async with client.stream('POST', ENDPOINT, headers=headers, json=body) as response:
                    if response.status_code == 429:
                        raise GeminiError('RATE_LIMITED')
                    if response.status_code in (401, 403):
                        raise GeminiError('EVALUATION_PROVIDER_AUTH')
                    if response.status_code != 200:
                        raise GeminiError('EVALUATION_PROVIDER_UNAVAILABLE')
                    raw = bytearray()
                    async for block in response.aiter_bytes():
                        raw.extend(block)
                        if len(raw) > MAX_RESPONSE_BYTES:
                            raise GeminiError('EVALUATION_PROVIDER_INVALID_RESPONSE')
            reply = json.loads(raw, object_pairs_hook=unique_pairs)
            model = reply['model']
            if model not in (ROUTE, ROUTE.split('/', 1)[1]):
                raise GeminiError('EVALUATION_PROVIDER_MODEL_MISMATCH')
            usage = reply.get('usage') or {}
            capture_usage(call, {'promptTokenCount': usage.get('prompt_tokens'),
                                 'candidatesTokenCount': usage.get('completion_tokens'),
                                 'totalTokenCount': usage.get('total_tokens')})
            choice = reply['choices'][0]
            if choice.get('finish_reason') != 'stop':
                raise GeminiError('EVALUATION_PROVIDER_INCOMPLETE')
            payload = json.loads(choice['message']['content'], object_pairs_hook=unique_pairs)
            if not isinstance(payload, dict):
                raise ValueError('Expected object')
            return {'payload': payload, 'usage': (call or {}).get('usage'),
                    'model_version': model, 'provider': 'omniroute-github'}
        except httpx.TimeoutException:
            raise GeminiError('EVALUATION_PROVIDER_TIMEOUT') from None
        except httpx.HTTPError:
            raise GeminiError('EVALUATION_PROVIDER_UNAVAILABLE') from None
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            raise GeminiError('EVALUATION_PROVIDER_INVALID_RESPONSE') from None
