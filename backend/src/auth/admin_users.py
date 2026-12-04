"""Account administration using the same users/grants as authentication."""
import asyncpg

ROLE_PRIORITY_SQL = """CASE r.role_code
    WHEN 'ADMINISTRATOR' THEN 0
    WHEN 'DATA_ENGINEER' THEN 1
    WHEN 'EVALUATOR' THEN 2
    WHEN 'RESEARCHER' THEN 3
    ELSE 4
END"""

USER_FIELDS = f'''u.user_id,u.email,u.full_name,u.is_active,u.created_at,u.updated_at,u.last_login_at,
 ARRAY(SELECT r.role_code::text FROM public.user_roles ur JOIN public.roles r USING(role_id)
       WHERE ur.user_id=u.user_id ORDER BY {ROLE_PRIORITY_SQL},r.role_code) AS roles,
 (SELECT count(*) FROM research_metrics.requests t WHERE t.user_id=u.user_id) AS trace_count'''

USER_LIST_ORDER = '''CASE
    WHEN 'ADMINISTRATOR' = ANY(role_list.roles) THEN 0
    WHEN 'DATA_ENGINEER' = ANY(role_list.roles) THEN 1
    WHEN 'EVALUATOR' = ANY(role_list.roles) THEN 2
    WHEN 'RESEARCHER' = ANY(role_list.roles) THEN 3
    ELSE 4
END ASC, u.created_at DESC, lower(u.email) ASC, u.user_id ASC'''


class UserAccessError(ValueError):
    pass


async def list_users(pool, *, search='', role='', offset=0, limit=20):
    pattern = '%'+search.strip()+'%'
    role_code = role.strip().upper()
    async with pool.acquire() as c:
        total = await c.fetchval(
            """SELECT count(*) FROM public.users u
            WHERE concat_ws(' ',u.full_name,u.email) ILIKE $1
              AND ($2::text = '' OR EXISTS (
                  SELECT 1 FROM public.user_roles ur JOIN public.roles r USING(role_id)
                  WHERE ur.user_id=u.user_id AND r.role_code::text=$2::text
              ))""",
            pattern,
            role_code,
        )
        rows = await c.fetch(
            f"""SELECT u.user_id,u.email,u.full_name,u.is_active,u.created_at,u.updated_at,u.last_login_at,
                role_list.roles,
                (SELECT count(*) FROM research_metrics.requests t WHERE t.user_id=u.user_id) AS trace_count
            FROM public.users u
            CROSS JOIN LATERAL (
                SELECT ARRAY(
                    SELECT r.role_code::text FROM public.user_roles ur JOIN public.roles r USING(role_id)
                    WHERE ur.user_id=u.user_id ORDER BY {ROLE_PRIORITY_SQL},r.role_code
                ) AS roles
            ) role_list
            WHERE concat_ws(' ',u.full_name,u.email) ILIKE $1
              AND ($2::text = '' OR $2::text = ANY(role_list.roles))
            ORDER BY {USER_LIST_ORDER}
            LIMIT $3 OFFSET $4""",
            pattern,
            role_code,
            limit,
            offset,
        )
        roles = await c.fetch(
            f'SELECT role_code,description FROM public.roles r ORDER BY {ROLE_PRIORITY_SQL},r.role_code'
        )
    return {'items':[dict(r) for r in rows],'total':total,'offset':offset,'limit':limit,
            'available_roles':[dict(r) for r in roles]}


async def get_user(pool, user_id):
    async with pool.acquire() as c:
        row = await c.fetchrow('SELECT '+USER_FIELDS+' FROM public.users u WHERE u.user_id=$1',user_id)
    return dict(row) if row else None


async def update_access(pool, user_id, actor, *, is_active, roles, expected_updated_at, reason):
    roles = sorted(set(roles))
    async with pool.acquire() as c:
        try:
            await c.execute('SELECT admin_ops.update_user_access($1,$2,$3,$4,$5,$6)',
                user_id,actor,is_active,roles,expected_updated_at,reason)
        except asyncpg.RaiseError as exc:
            code=str(exc).splitlines()[0]
            if code not in {'USER_NOT_FOUND','USER_ACCESS_CHANGED','USER_ROLES_INVALID','USER_REASON_REQUIRED',
                            'CANNOT_REMOVE_OWN_ADMIN_ACCESS','LAST_ACTIVE_ADMIN_REQUIRED','ACTOR_NOT_ADMINISTRATOR'}:raise
            raise UserAccessError(code) from None
    return await get_user(pool,user_id)


async def conversations(pool, user_id, *, offset=0, limit=20):
    async with pool.acquire() as c:
        async with c.transaction(readonly=True):
            # Reuse chat's owner-scoped RLS role even for an authenticated admin view.
            await c.execute('SET LOCAL ROLE finmind_chat_runtime')
            await c.fetchval("SELECT set_config('app.chat_user_id',$1,true)",str(user_id))
            total = await c.fetchval('SELECT count(*) FROM research_chat.conversations WHERE user_id=$1',user_id)
            rows = await c.fetch('''SELECT conversation_id,preview,saved_at,turns FROM research_chat.conversations
                WHERE user_id=$1 ORDER BY saved_at DESC,conversation_id LIMIT $2 OFFSET $3''',user_id,limit,offset)
    return {'items':[dict(r) for r in rows],'total':total,'offset':offset,'limit':limit}
