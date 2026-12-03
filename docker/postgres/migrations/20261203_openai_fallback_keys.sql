-- Additive provider-specific key storage. No existing Gemini data is changed.
BEGIN;
CREATE TABLE IF NOT EXISTS research_metrics.openai_keys
    (LIKE research_metrics.gemini_keys INCLUDING ALL);
CREATE TABLE IF NOT EXISTS research_metrics.openai_env_keys
    (LIKE research_metrics.gemini_env_keys INCLUDING ALL);
-- Preserve the same least-privilege runtime access as the existing key store.
DO $$
DECLARE t text; g record;
BEGIN
  FOREACH t IN ARRAY ARRAY['keys','env_keys'] LOOP
    FOR g IN SELECT grantee, privilege_type FROM information_schema.role_table_grants
      WHERE table_schema='research_metrics' AND table_name='gemini_'||t LOOP
      EXECUTE format('GRANT %s ON TABLE research_metrics.%I TO %I',
                     g.privilege_type, 'openai_'||t, g.grantee);
    END LOOP;
  END LOOP;
END $$;
COMMIT;
