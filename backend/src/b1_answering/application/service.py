"""B1 retrieval-to-draft composition with an opt-in B3 verification wrapper."""
import asyncio
import copy
import time
from ...core.usage_tracking import stage
from ..core.policy import Budget, Limits, PolicyError
from ..evidence.citations import CitationError, prepare_evidence, validate_draft
from ..evidence.prompt import PROMPT_VERSION, build_request
from ..evidence import grounded
from ..providers.gemini import GeminiError, GeminiProvider
from .presentation import present_answer


@stage('answer')
async def _complete_b1(question, result, *, provider, limits=None, budget=None):
    limits = limits or (budget.limits if budget is not None else Limits.load())
    budget = budget if budget is not None else Budget(limits)
    if budget.limits != limits or getattr(provider, 'limits', limits) != limits:
        raise PolicyError('LIMITS_MISMATCH')
    out, trace = copy.deepcopy(result), []
    natural = result.get('execution_mode') == 'LIVE'
    manifest = {
        'mode': 'B1', 'config_version': limits.version, 'model_requested': limits.model,
        'model_returned': None, 'prompt_version': grounded.PROMPT_VERSION if natural else PROMPT_VERSION,
        'max_input_tokens': limits.max_input_tokens, 'max_output_tokens': limits.max_output_tokens,
        'read_timeout_seconds': limits.read_timeout_seconds, 'retrieval_mode': result.get('execution_mode'),
        'retrieval_backend': result.get('retrieval_backend', 'fixture'),
        'billing_policy': 'FREE_TIER_ATTESTED_ONLY',
        'components': {'gemini': False, 'citation_binding': True, 'extractive_claim_check': not natural,
                       'support_quote_check': natural, 'numeric_source_check': natural,
                       'b3_evidence_gate': False, 'b3_answer_verification': False, 'tools': False},
    }

    def finish(status, code, message, draft=None):
        if draft and natural:
            draft = present_answer(draft, evidence, result.get('scope') or {})
            from ..evidence.news_policy import present_news
            if manifest.get('response_mode') != 'SOURCE_EXTRACT':
                draft = present_news(draft, evidence, result.get('scope') or {})
            if not draft['draft'].strip():
                return failure('UNSUPPORTED_CLAIM')
            if draft.get('presentation'):
                manifest['answer_style_version'] = draft['presentation']['version']
        snapshot = budget.snapshot()
        out['answering'] = {
            'status': status, 'reason_code': code, 'message': message,
            'draft': draft['draft'] if draft else None,
            'claims': draft['claims'] if draft else [], 'citations': draft['citations'] if draft else [],
            'cautions': draft.get('cautions', []) if draft else [],
            'presentation': draft.get('presentation') if draft else None,
            'manifest': manifest, 'trace': trace + [{'event': 'budget_snapshot', **snapshot}], 'budget': snapshot,
        }
        return out

    def failure(code):
        if (natural and result.get('scope', {}).get('source_type')=='BCTC'
                and code in ('GEMINI_UNAVAILABLE','GEMINI_TIMEOUT')):
            row = grounded.source_row_fallback(evidence,result['scope'],reason_code=code)
            if row:
                manifest['response_mode']='SOURCE_EXTRACT'
                trace.append({'event':'financial_source_row_on_provider_outage','generation_failure':code})
                return finish('DRAFT_READY','SOURCE_EXTRACT_FALLBACK',
                              'Trả dòng chỉ tiêu từ nguồn đã kiểm tra khi dịch vụ diễn đạt tạm thời lỗi.',row)
        if (natural and result.get('scope', {}).get('_allow_source_extract')
                and code in ('GEMINI_UNAVAILABLE', 'GEMINI_TIMEOUT', 'PROVIDER_NOT_CONFIGURED',
                             'INVALID_CITATION', 'UNSUPPORTED_CLAIM', 'INVALID_GEMINI_RESPONSE')):
            from ..evidence.news_extract import source_excerpt
            excerpt = source_excerpt(question, evidence, result['scope'])
            if excerpt:
                excerpt['draft'] = 'Trích nguyên văn từ tài liệu:\n' + excerpt['draft']
                manifest['response_mode'] = 'SOURCE_EXTRACT'
                trace.append({'event':'indexed_news_source_excerpt','generation_failure':code})
                return finish('DRAFT_READY', 'NEWS_SOURCE_EXTRACT',
                              'Hiển thị đoạn nguồn đã kiểm tra trích dẫn; không phải bản diễn đạt của mô hình.', excerpt)
        if code in ('NO_EVIDENCE', 'INVALID_EVIDENCE', 'INVALID_CITATION', 'UNSUPPORTED_CLAIM'):
            return finish('INSUFFICIENT_EVIDENCE', code, 'Chưa đủ bằng chứng phù hợp để trả lời.')
        if code in ('INPUT_LIMIT_EXCEEDED', 'CALL_LIMIT_EXCEEDED', 'BUDGET_EXCEEDED', 'OUTPUT_LIMIT_EXCEEDED', 'USAGE_LIMIT_EXCEEDED'):
            return finish('BUDGET_EXCEEDED', code, 'Yêu cầu đã chạm giới hạn cấu hình; không gọi lại tự động.')
        return finish('SYSTEM_UNAVAILABLE', code, 'Dịch vụ tạm thời chưa phản hồi hợp lệ; vui lòng thử lại sau.')

    if result.get('status') != 'EVIDENCE_READY':
        trace.append({'event': 'retrieval_not_ready'})
        return finish('SKIPPED', 'UPSTREAM_NOT_READY', 'Giữ phản hồi của bước hiểu câu hỏi và tìm bằng chứng.')
    try:
        evidence = prepare_evidence(result.get('evidence_pack'))
        if natural and result.get('scope', {}).get('_allow_source_extract'):
            from ..evidence.news_extract import missing_quarters, missing_years
            missing = missing_quarters(question, evidence)
            if missing:
                return finish('INSUFFICIENT_EVIDENCE', 'REQUESTED_PERIOD_NOT_IN_SOURCE',
                              'Tài liệu tìm thấy không cung cấp thông tin cho quý ' + ', '.join(missing) + '; không suy ra từ quý khác.')
            years=missing_years(question,evidence)
            if years:
                return finish('INSUFFICIENT_EVIDENCE','REQUESTED_PERIOD_NOT_IN_SOURCE',
                              'Tài liệu tìm thấy không cung cấp thông tin cho năm ' + ', '.join(years) + '; không lấy số liệu của năm khác để trả lời.')
        if provider is None:
            return failure('PROVIDER_NOT_CONFIGURED')
        request = (grounded.build_grounded_request(question, evidence, limits, result.get('scope'))
                   if natural else build_request(question, evidence, limits))
    except CitationError as exc:
        return failure(exc.code)
    snap = budget.snapshot()
    if snap['calls_used'] >= limits.max_generation_calls or limits.max_total_tokens - snap['tokens_reserved'] < limits.max_output_tokens:
        return failure('BUDGET_EXCEEDED')
    deadline = time.monotonic() + limits.read_timeout_seconds

    async def bounded(factory):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        value = await asyncio.wait_for(factory(), remaining)
        if time.monotonic() > deadline:
            raise TimeoutError()
        return value

    try:
        tokens = await bounded(lambda: provider.count_tokens(request))
        ticket = budget.reserve(tokens)
    except TimeoutError:
        return failure('GEMINI_TIMEOUT')
    except (GeminiError, PolicyError) as exc:
        return failure(exc.code)
    trace.append({'event': 'generation_reserved', 'input_tokens': tokens})
    manifest['components']['gemini'] = isinstance(provider, GeminiProvider) or isinstance(getattr(provider,'delegate',None), GeminiProvider)

    def retain_unknown():
        try:
            budget.settle(ticket, None)
        except PolicyError:
            pass

    try:
        generated = await bounded(lambda: provider.generate(request))
    except BaseException as exc:
        retain_unknown()
        if isinstance(exc, TimeoutError):
            return failure('GEMINI_TIMEOUT')
        if isinstance(exc, GeminiError):
            return failure(exc.code)
        raise  # Cancellation, system interrupts and unexpected programming errors propagate.
    if not isinstance(generated, dict):
        retain_unknown()
        return failure('INVALID_GEMINI_RESPONSE')
    manifest['model_returned'] = generated.get('model_version')
    try:
        budget.settle(ticket, generated.get('usage'))
    except PolicyError as exc:
        return failure(exc.code)
    payload = generated.get('payload')
    if (natural and isinstance(payload, dict) and payload.get('claims') == []
            and (result.get('scope') or {}).get('source_type') != 'BCTC'):
        scope = result.get('scope') or {}
        from ..evidence.grounded import _fold
        import re
        if (scope.get('source_type') == 'NEWS' and scope.get('_allow_source_extract')
                and scope.get('_admin_source_url')
                and re.search(r'\b(?:tom tat|noi dung|noi gi|noi ve gi|ke ro hon)\b', _fold(question))):
            from ..evidence.news_extract import source_excerpt
            excerpt = source_excerpt('Tóm tắt', evidence, scope)
            if excerpt:
                excerpt['draft'] = 'Trích nguyên văn từ bài viết:\n' + excerpt['draft']
                manifest['response_mode'] = 'SOURCE_EXTRACT'
                trace.append({'event': 'verified_article_excerpt_on_empty_summary'})
                return finish('DRAFT_READY', 'NEWS_SOURCE_EXTRACT',
                              'Đoạn nguồn của bài viết đã được kiểm tra trích dẫn.', excerpt)
        # The model read the passages and found no answer in them (the prompt asks for empty claims then).
        # That is a finding about the documents, not a failed verification, so say it plainly.
        trace.append({'event': 'model_found_no_answer_in_sources'})
        return finish('INSUFFICIENT_EVIDENCE', 'NOT_STATED_IN_SOURCE',
                      'Các đoạn tài liệu tìm được không nêu thông tin được hỏi.')
    try:
        draft = (grounded.validate_grounded(generated.get('payload'), evidence, result.get('scope'))
                 if natural else validate_draft(generated.get('payload'), evidence))
    except CitationError as exc:
        if natural:
            if exc.code in ('UNSUPPORTED_CLAIM', 'INVALID_CITATION') and result.get('scope', {}).get('source_type') == 'NEWS':
                from ..evidence.news_binding import bind_article_quotes
                rebound = bind_article_quotes(generated.get('payload'), evidence, result['scope'])
                if rebound:
                    try:
                        news_draft = grounded.validate_grounded(rebound[0], evidence, result['scope'])
                    except CitationError:
                        pass
                    else:
                        trace.append({'event': 'article_quotes_bound', 'bindings': rebound[1]})
                        return finish('DRAFT_READY', 'NEWS_QUOTE_BOUND',
                                      'Bản tóm tắt có đoạn trích từ đúng nội dung bài.', news_draft)
            partial = grounded.keep_supported_claims(generated.get('payload'), evidence, result.get('scope'))
            if partial:
                trace.append({'event': 'unsupported_claims_dropped', 'reason_code': exc.code,
                              'kept': len(partial['claims'])})
                return finish('DRAFT_READY', 'PARTIAL_CLAIMS',
                              'Chỉ giữ các ý khớp nguyên văn nguồn; các ý khác đã bị lược.', partial)
            draft = grounded.source_row_fallback(evidence, result.get('scope'), reason_code=exc.code)
            if draft:
                trace.append({'event': 'draft_bound_to_source_row', 'reason_code': exc.code})
                return finish('DRAFT_READY', 'SOURCE_EXTRACT_FALLBACK',
                              'Trả lời trực tiếp theo đúng dòng chỉ tiêu trong nguồn; '
                              'Gemini chưa tạo được bản diễn đạt hợp lệ.', draft)
        return failure(exc.code)
    trace.append({'event': 'draft_bound_to_evidence'})
    return finish('DRAFT_READY', 'SUCCESS',
                  'Bản nháp diễn đạt từ bằng chứng có trích dẫn.' if natural
                  else 'Bản nháp trích nguyên văn từ nguồn ứng viên.', draft)


async def complete_retrieval(question, result, *, provider, limits=None, budget=None, b3_enabled=None):
    """Opt-in verification around every draft/fallback from the answering pipeline."""
    from ...b3_verification.service import complete_verified, enabled
    if enabled(b3_enabled):
        return await complete_verified(question, result, provider=provider, limits=limits,
                                       budget=budget, answerer=_complete_b1)
    return await _complete_b1(question, result, provider=provider, limits=limits, budget=budget)


async def answer_question(question, session_id, *, context=None, provider, limits=None, budget=None, retriever=None):
    from src.retrieval_orchestration.retrieval_flow.orchestrator import orchestrate
    result = await orchestrate(question, session_id, context=context, retriever=retriever)
    return await complete_retrieval(question, result, provider=provider, limits=limits, budget=budget)
