-- Nullable identities preserve imported history and scheduled/system actors.
ALTER TABLE research_metrics.requests ADD COLUMN IF NOT EXISTS user_id uuid
 REFERENCES public.users(user_id) ON DELETE SET NULL;
ALTER TABLE research_metrics.requests ADD COLUMN IF NOT EXISTS conversation_id uuid
 REFERENCES research_chat.conversations(conversation_id) ON DELETE SET NULL;
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='research_metrics.requests'::regclass
                AND conname='requests_conversation_owner_fkey') THEN
  ALTER TABLE research_metrics.requests ADD CONSTRAINT requests_conversation_owner_fkey
   FOREIGN KEY(conversation_id,user_id)
   REFERENCES research_chat.conversations(conversation_id,user_id) ON DELETE SET NULL;
 END IF;
END $$;
CREATE INDEX IF NOT EXISTS requests_user_created_idx ON research_metrics.requests(user_id,created_at DESC);
CREATE INDEX IF NOT EXISTS requests_conversation_idx ON research_metrics.requests(conversation_id);
ALTER TABLE admin_ops.audit ADD COLUMN IF NOT EXISTS note text;

CREATE OR REPLACE FUNCTION admin_ops.attach_actor_user() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.actor_user_id := NULL;
 IF NEW.actor ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
  SELECT u.user_id INTO NEW.actor_user_id FROM public.users u WHERE u.user_id=NEW.actor::uuid;
 END IF;
 RETURN NEW;
END $$;

DO $$ DECLARE target text; schema_name text; table_name text;
BEGIN
 FOREACH target IN ARRAY ARRAY['admin_ops.jobs','admin_ops.reviews','admin_ops.audit',
   'research_metrics.budget_versions','research_metrics.limit_versions','research_metrics.eval_runs',
   'research_metrics.gemini_keys','research_metrics.gemini_env_keys'] LOOP
  schema_name := split_part(target,'.',1); table_name := split_part(target,'.',2);
  EXECUTE format('ALTER TABLE %I.%I ADD COLUMN IF NOT EXISTS actor_user_id uuid REFERENCES public.users(user_id) ON DELETE SET NULL',schema_name,table_name);
  EXECUTE format('DROP TRIGGER IF EXISTS resolve_actor_user ON %I.%I',schema_name,table_name);
  EXECUTE format('CREATE TRIGGER resolve_actor_user BEFORE INSERT OR UPDATE OF actor ON %I.%I FOR EACH ROW EXECUTE FUNCTION admin_ops.attach_actor_user()',schema_name,table_name);
  EXECUTE format('UPDATE %I.%I t SET actor_user_id=u.user_id FROM public.users u WHERE lower(t.actor)=u.user_id::text AND t.actor_user_id IS NULL',schema_name,table_name);
 END LOOP;
END $$;
