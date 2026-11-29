# Shared admin state on PostgreSQL

## Goal

Move the admin queue and research telemetry from the local `control.sqlite` and
`research-metrics.sqlite` files to PostgreSQL so several backend processes see
the same jobs, reviews, limits, evaluations, and Gemini key state. Preserve the
existing HTTP contracts. Keep the SQLite files available for rollback until a
verified cutover.

## Storage contract

- `admin_ops` owns `config`, `jobs`, `articles`, `reviews`, `job_articles`, and
  `audit`. The current SQLite `serving_corpus` row maps to the existing
  `public.admin_serving_corpus`, not to a new table.
- `research_metrics` owns `metadata`, `requests`, `budget_versions`,
  `limit_versions`, `eval_runs`, `eval_results`, `gemini_keys`, and
  `gemini_env_keys`.
- Preserve text IDs and fingerprints; use identity columns for the three
  SQLite integer IDs. Preserve unique daily keys, article digests, and Gemini
  fingerprints. Store JSON in `jsonb`, timestamps in `timestamptz`, and switches
  in `boolean`. Keep actor strings, including system actors.
- A PostgreSQL job claim uses a lease with an owner and expiration. Recovery
  must not mark a job running on another machine as stopped.
- Budget and limit versions use monotonic version columns instead of SQLite
  `rowid`. The key encryption secret stays outside the database; all backend
  processes must use the same `GEMINI_KEYS_SECRET`.

## Cutover

Install the schema on an isolated PostgreSQL database, then enable PostgreSQL
storage in one backend. Stop admin writes, import the SQLite rows while
preserving IDs, advance identity sequences, compare counts and key records,
start the backend with PostgreSQL storage, and exercise the admin and chat
paths. Retain the SQLite files and a database backup until verification.
Do not apply to the shared VPS as part of the repository implementation.
