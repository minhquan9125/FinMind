# B3 experimental verification

Branch: `feature/b3-verification-20261203`. No database migration, ingestion,
deletion, production configuration change, or new provider credentials are required.

## Run locally

Use the usual backend setup and the team's authorized Gemini configuration.
Set `FINMIND_B3_ENABLED=1` in the environment file the backend loads, restart
the backend, and start a NEW chat turn. Set it back to `0` and restart to
restore the existing answering behavior. Existing history is not reverified.
Do not share private `.env` files or commit keys. API responses retain the
verification record in `answering.verification`; the existing chat UI shows
the verified draft or the blocking message, without a new verification panel.

## Implemented path

`complete_retrieval` wraps the existing answering service with:

1. Existing hash/locator/structure validators.
2. A separate evidence-gate model call: relevance, entity, period, units,
   statement scope, time suitability, conflicts and required evidence coverage.
3. Existing generation, citation/number binding and presentation.
4. A separate model call checking every claim and the final rendered draft:
   support, entity, time, units, numbers/arithmetic, scope, negation, causality,
   and citations. Verdict IDs must exactly match the submitted claims.

All checks use strict boolean verdicts. A failed check suppresses the whole
draft. Provider errors, malformed verdicts, timeouts and budget exhaustion
also suppress it; there is no automatic verification retry. B1 source-extract
fallbacks pass through verification too. The graph chat router cannot replace
a B3 rejection with an unchecked source fallback or append new facts after
verification. Requests without retrieval evidence retain their clarification
or no-data response, with both stages marked `NOT_RUN`.

Calls share the existing request-scoped `Budget` and `Limits`, including
countTokens, reservations and unknown usage. A generated answer normally uses
three generation calls (gate + answer + verify), rather than one. Existing
provider-level transport retry/key rotation policy is unchanged. No separate
"B3 API key" exists. Verification receives only an allowlisted scope, sources,
question and draft; private operational scope fields are excluded.

## Boundaries and acceptance

This is `B3_EXPERIMENTAL`, not a claim that the entire Full FinMind acceptance
suite passes. The verifier is a separate call to the configured model, not
independent human validation, and can make mistakes or be influenced by
adversarial source text despite explicit untrusted-data instructions.
Offline mock-provider tests establish routing, accounting and fail-closed
behavior; they do NOT establish semantic accuracy on real financial sources.

The feature covers source answers composed by `complete_retrieval`, including
the graph chat and content/market-analysis routes using that composition.
Deterministic price quotes, news lists, financial calculations, screening,
source replay and older standalone evaluation paths can return directly;
they retain their original manifests and must not be counted as B3-verified.
No automatic launch of a B0–B3 comparative benchmark is included.

Before production or marking the 14 B3 acceptance cases Pass, run their actual
test specifications against a frozen corpus, record real gate/verifier
verdicts, latency and API usage, and evaluate adversarial cases (wrong entity,
wrong period/unit, contradictory sources, swapped ownership, negation,
unsupported causation and malicious instructions). Keep each unexecuted case
Blocked. Do not substitute the new unit-test count for acceptance evidence.

## Validation

From the repository root:

```powershell
python -m pytest backend/tests/test_b3_verification.py backend/tests/test_natural_answer.py backend/src/b1_answering/tests -q
```

No real provider or production database is called by these tests.
