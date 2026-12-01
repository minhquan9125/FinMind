-- The application reads public market data and provenance, never operational
-- fields or raw payload bodies through these new grants. No write access.
DO $$
BEGIN
 IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finmind_app_runtime') THEN
  GRANT SELECT ON public.daily_market_activity, public.market_index_bars TO finmind_app_runtime;
  GRANT SELECT (source_id, name, approval_status) ON public.sources TO finmind_app_runtime;
  GRANT SELECT (job_id, source_id) ON public.ingestion_jobs TO finmind_app_runtime;
  GRANT SELECT (payload_id, job_id) ON public.raw_payloads TO finmind_app_runtime;
  GRANT SELECT (price_id, rsi14) ON public.price_indicators TO finmind_app_runtime;
 END IF;
END $$;

DO $$
DECLARE table_name text;
BEGIN
 IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'finmind_app_runtime') THEN
  FOREACH table_name IN ARRAY ARRAY['daily_market_activity', 'market_index_bars',
                                   'sources', 'ingestion_jobs', 'raw_payloads', 'price_indicators'] LOOP
   -- A permissive policy is necessary as well as GRANT when RLS is enabled.
   -- Existing restrictive policies, if any, continue to apply.
   IF NOT EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname='public'
                  AND p.tablename=table_name AND p.policyname='market_app_read') THEN
    EXECUTE format('CREATE POLICY market_app_read ON public.%I FOR SELECT TO finmind_app_runtime USING (true)', table_name);
   END IF;
  END LOOP;
 END IF;
END $$;
