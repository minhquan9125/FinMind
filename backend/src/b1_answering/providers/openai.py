"""OpenAI Responses adapter. Same evidence request and validators as Gemini."""
import copy
import json
import re

import httpx

from .gemini import GeminiError, MAX_RESPONSE_BYTES
from ...core.usage_tracking import begin_generation, capture_usage

DEFAULT_MODEL = 'gpt-6.1-terra'


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('duplicate field')
        result[key] = value
    return result


def response_body(request, model):
    system = '\n'.join(p['text'] for p in request.get('systemInstruction', {}).get('parts', []) if 'text' in p)
    messages = [{'role': 'developer', 'content': system}]
    for message in request.get('contents', []):
        messages.append({'role': 'assistant' if message.get('role') == 'model' else 'user',
                         'content': '\n'.join(p['text'] for p in message.get('parts', []) if 'text' in p)})
    config = request['generationConfig']
    schema = copy.deepcopy(config.get('responseJsonSchema') or config.get('responseSchema'))
    # Strict mode requires every property to be required. Existing schemas already
    # require the citation fields; keep optional fields optional for other callers.
    return {'model': model, 'input': messages, 'store': False,
            'max_output_tokens': config['maxOutputTokens'],
            'reasoning': {'effort': 'none'},
            'text': {'format': {'type': 'json_schema', 'name': 'finmind_answer',
                                'schema': schema, 'strict': False}}}


class OpenAIProvider:
    def __init__(self, limits, *, key_source, model=DEFAULT_MODEL, transport=None):
        if not re.fullmatch(r'[a-zA-Z0-9._-]{1,100}', model):
            raise ValueError('INVALID_OPENAI_MODEL')
        self.limits, self._key_source, self.model, self._transport = limits, key_source, model, transport

    def __repr__(self):
        return f'OpenAIProvider(model={self.model!r})'

    def available(self):
        try:
            return bool(self._key_source()[0])
        except Exception:
            # A key-store outage must not prevent the primary provider answering.
            return False

    async def _post(self, endpoint, body):
        keys = list(self._key_source()[0])
        if not keys:
            raise GeminiError('OPENAI_NOT_CONFIGURED')
        for key in keys:
            try:
                async with httpx.AsyncClient(transport=self._transport, trust_env=False,
                        timeout=httpx.Timeout(self.limits.read_timeout_seconds, connect=10),
                        follow_redirects=False) as client:
                    async with client.stream('POST', 'https://api.openai.com/v1/' + endpoint,
                            headers={'Authorization': 'Bearer ' + key}, json=body) as response:
                        # Credential/quota rejection can try another configured OpenAI key.
                        if response.status_code in (401, 403, 429):
                            error = 'OPENAI_RATE_LIMITED' if response.status_code == 429 else 'OPENAI_KEY_REJECTED'
                            continue
                        if response.status_code != 200:
                            raise GeminiError('OPENAI_UNAVAILABLE')
                        raw = bytearray()
                        async for chunk in response.aiter_bytes():
                            raw.extend(chunk)
                            if len(raw) > MAX_RESPONSE_BYTES:
                                raise GeminiError('INVALID_OPENAI_RESPONSE')
                        try:
                            data = json.loads(raw, object_pairs_hook=unique_pairs)
                            if not isinstance(data, dict): raise ValueError()
                            return data
                        except (ValueError, UnicodeError):
                            raise GeminiError('INVALID_OPENAI_RESPONSE') from None
            except httpx.TimeoutException:
                raise GeminiError('OPENAI_TIMEOUT') from None
            except httpx.HTTPError:
                raise GeminiError('OPENAI_UNAVAILABLE') from None
        raise GeminiError(error)

    async def count_tokens(self, request):
        body = response_body(request, self.model)
        data = await self._post('responses/input_tokens',
                                {k: body[k] for k in ('model', 'input', 'text')})
        tokens = data.get('input_tokens')
        if type(tokens) is not int or tokens < 0:
            raise GeminiError('INVALID_OPENAI_RESPONSE')
        return tokens

    async def generate(self, request):
        call = begin_generation(self.model)
        data = await self._post('responses', response_body(request, self.model))
        usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
        capture_usage(call, dict(zip(('promptTokenCount', 'candidatesTokenCount', 'totalTokenCount'),
                                    (usage.get(k) for k in ('input_tokens', 'output_tokens', 'total_tokens')))))
        if data.get('status') == 'incomplete':
            raise GeminiError('OUTPUT_LIMIT_EXCEEDED')
        if data.get('status') != 'completed':
            raise GeminiError('OPENAI_UNAVAILABLE')
        texts = []
        output = data.get('output')
        if not isinstance(output, list): raise GeminiError('INVALID_OPENAI_RESPONSE')
        for item in output:
            if not isinstance(item, dict): raise GeminiError('INVALID_OPENAI_RESPONSE')
            if item.get('type') != 'message': continue
            content = item.get('content')
            if not isinstance(content, list): raise GeminiError('INVALID_OPENAI_RESPONSE')
            for part in content:
                if not isinstance(part, dict): raise GeminiError('INVALID_OPENAI_RESPONSE')
                if part.get('type') == 'refusal': raise GeminiError('OPENAI_BLOCKED')
                if part.get('type') == 'output_text': texts.append(part.get('text', ''))
        try:
            payload = json.loads(''.join(texts), object_pairs_hook=unique_pairs)
            if not isinstance(payload, dict): raise ValueError()
        except (TypeError, ValueError):
            raise GeminiError('INVALID_OPENAI_RESPONSE') from None
        return {'payload': payload, 'usage': {k: usage.get(k) for k in ('input_tokens', 'output_tokens', 'total_tokens')},
                'model_version': data.get('model') or self.model, 'provider': 'openai'}


async def probe_key(key, model=DEFAULT_MODEL, *, transport=None):
    """Validate access without generating or returning provider error bodies."""
    try:
        async with httpx.AsyncClient(transport=transport, trust_env=False, timeout=10, follow_redirects=False) as client:
            response = await client.get('https://api.openai.com/v1/models/' + model,
                                        headers={'Authorization': 'Bearer ' + key})
        if response.status_code == 200: return 'OK'
        if response.status_code in (401, 403): return 'INVALID'
        if response.status_code == 404: return 'MODEL_UNAVAILABLE'
        if response.status_code == 429: return 'QUOTA'
    except httpx.HTTPError:
        pass
    return 'UNAVAILABLE'
