-- A narrow privileged operation; keep the existing trigger that prevents normal
-- runtime INSERTs from assigning ADMINISTRATOR. No superuser grant to the app.
CREATE OR REPLACE FUNCTION admin_ops.update_user_access(
 target uuid, actor uuid, active boolean, new_roles text[], expected timestamptz, reason text
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE existing public.users%ROWTYPE; was_admin boolean; admin_count bigint; distinct_roles text[];
BEGIN
 PERFORM pg_advisory_xact_lock(hashtextextended('finmind:user-access',0));
 IF NOT EXISTS(SELECT 1 FROM public.users u JOIN public.user_roles ur USING(user_id)
               JOIN public.roles r USING(role_id)
               WHERE u.user_id=actor AND u.is_active AND r.role_code='ADMINISTRATOR') THEN
  RAISE EXCEPTION 'ACTOR_NOT_ADMINISTRATOR';
 END IF;
 SELECT * INTO existing FROM public.users WHERE user_id=target FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'USER_NOT_FOUND'; END IF;
 IF existing.updated_at IS DISTINCT FROM expected THEN RAISE EXCEPTION 'USER_ACCESS_CHANGED'; END IF;
 IF reason IS NULL OR length(trim(reason))<3 OR length(reason)>1000 THEN RAISE EXCEPTION 'USER_REASON_REQUIRED'; END IF;
 SELECT array_agg(DISTINCT r ORDER BY r) INTO distinct_roles FROM unnest(new_roles) r;
 IF coalesce(cardinality(distinct_roles),0)=0 OR
    (SELECT count(*) FROM public.roles WHERE role_code=ANY(distinct_roles))<>cardinality(distinct_roles) THEN
  RAISE EXCEPTION 'USER_ROLES_INVALID';
 END IF;
 IF target=actor AND (NOT active OR NOT 'ADMINISTRATOR'=ANY(distinct_roles)) THEN
  RAISE EXCEPTION 'CANNOT_REMOVE_OWN_ADMIN_ACCESS';
 END IF;
 SELECT EXISTS(SELECT 1 FROM public.user_roles ur JOIN public.roles r USING(role_id)
               WHERE ur.user_id=target AND r.role_code='ADMINISTRATOR') INTO was_admin;
 IF existing.is_active AND was_admin AND (NOT active OR NOT 'ADMINISTRATOR'=ANY(distinct_roles)) THEN
  SELECT count(DISTINCT u.user_id) INTO admin_count FROM public.users u
   JOIN public.user_roles ur USING(user_id) JOIN public.roles r USING(role_id)
   WHERE u.is_active AND r.role_code='ADMINISTRATOR';
  IF admin_count<=1 THEN RAISE EXCEPTION 'LAST_ACTIVE_ADMIN_REQUIRED'; END IF;
 END IF;
 UPDATE public.users SET is_active=active,updated_at=clock_timestamp() WHERE user_id=target;
 DELETE FROM public.user_roles WHERE user_id=target;
 INSERT INTO public.user_roles(user_id,role_id) SELECT target,role_id FROM public.roles WHERE role_code=ANY(distinct_roles);
 UPDATE public.sessions SET revoked_at=now() WHERE user_id=target AND revoked_at IS NULL;
 INSERT INTO admin_ops.audit(actor,action,resource,at,note)
 VALUES(actor::text,'USER_ACCESS_UPDATE',target::text,now(),trim(reason));
END $$;
REVOKE ALL ON FUNCTION admin_ops.update_user_access(uuid,uuid,boolean,text[],timestamptz,text) FROM PUBLIC;
