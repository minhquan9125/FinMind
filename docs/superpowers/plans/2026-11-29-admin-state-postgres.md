# Shared Admin State Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the existing admin queue and research telemetry available from PostgreSQL across backend processes.

**Architecture:** Keep existing service and HTTP interfaces. Add versioned PostgreSQL schema, repository adapters, a read-only-by-default importer, and a guarded cutover flag. Use the existing shared serving pointer.

**Tech Stack:** Python, asyncpg, PostgreSQL, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-11-29-admin-state-postgres.md`

## Global Constraints

- Never apply migrations or copy records to the shared VPS during development.
- Keep existing SQLite data and encryption unchanged until cutover is verified.
- No new `public.queries`, `public.evaluation_runs`, or other deleted ERD tables.
- Preserve HTTP response shapes and admin authorization.

## Tasks

- [x] Add the 14-table migration and PostgreSQL advisory locks; apply it on isolated PostgreSQL 16.
- [x] Switch the admin queue behind an explicit storage setting; verify competing job and worker claims through separate connections.
- [x] Switch research metrics, budget, limits, evaluation, and encrypted Gemini key storage; verify round trips and decrypt an imported key.
- [x] Add a transactional SQLite-to-PostgreSQL importer for empty target tables; preserve IDs, advance identity sequences, and verify all 14 non-empty source tables.
- [x] Exercise admin API reads and worker recovery, document cutover and rollback, and confirm Git diff checks.
