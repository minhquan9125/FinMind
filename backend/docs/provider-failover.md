# Chat provider failover

Gemini remains the primary answer provider. Admin → Configuration contains an
independent **OpenAI fallback** key card. Keys are encrypted using the existing
dedicated `GEMINI_KEYS_SECRET` with a separate provider-specific HKDF salt, stored
in `research_metrics.openai_keys`, and never returned by the API. Apply
`docker/postgres/migrations/20261203_openai_fallback_keys.sql` before deploying.
Existing Gemini encrypted values remain compatible.

`GEMINI_FAILOVER_TIMEOUT_SECONDS` defaults to 30. The timer covers Gemini input
counting and answer generation. Transport timeout, unavailable credentials,
quota exhaustion and service outages can trigger one OpenAI attempt. With no
enabled OpenAI key, Gemini keeps its existing deadline. Each new question starts
with Gemini; there is no permanent provider switch.

The existing answer timeout remains the total deadline for both providers. Keep
it greater than 30 seconds to leave time for OpenAI. Every generation attempt
reserves its own token/call budget; an interrupted Gemini generation retains its
unknown-usage reservation. A client timeout cannot guarantee that the remote
provider stopped processing or billing. Cancellations, content refusals, invalid
JSON, budget failures and citation failures do not trigger failover.

The fallback uses the OpenAI Responses API, the same retrieved passages and JSON
schema, and the existing citation/grounding validators. No browsing or external
tools are enabled. `OPENAI_MODEL` defaults to `gpt-6.1-terra` with reasoning effort
`none`; changing the model requires checking its parameter support and restarting
the backend. Model access and generation quota depend on the OpenAI API account.
The non-generating key probe checks model access, not paid generation availability.

OpenAI is billed to its API account. The Gemini free-tier setting does not make
OpenAI free. Admin usage records actual provider models and reported token usage;
missing pricing is marked unpriced, and timed-out generation usage is unknown.
Key add/toggle/delete changes are picked up within five seconds without restart.

Short intent classification, embeddings, OCR, ingestion and market-data providers
keep their separate implementations/time limits.

Validation uses mocked transports for timeout, quota, safe error codes, key-store
isolation, authentication, cancellation, budget conservation and citation rejection.
A real paid OpenAI answer must be checked after adding an enabled API key.

API references: [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create),
[input counting](https://developers.openai.com/api/reference/resources/responses/subresources/input_tokens/methods/count),
[model](https://developers.openai.com/api/docs/models/gpt-6.1-terra).
