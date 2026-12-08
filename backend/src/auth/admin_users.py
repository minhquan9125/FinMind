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

ACTIVE_ADMINS_SQL = """SELECT DISTINCT u.user_id, u.email
FROM public.users u
JOIN public.user_roles ur USING(user_id)
JOIN public.roles r USING(role_id)
WHERE u.is_active IS TRUE AND r.role_code = 'ADMINISTRATOR'"""

ADMIN_CANDIDATES_SQL = f"""SELECT u.user_id, u.email, u.full_name, u.is_active, u.updated_at,
    ARRAY(
        SELECT r.role_code::text FROM public.user_roles ur JOIN public.roles r USING(role_id)
        WHERE ur.user_id=u.user_id ORDER BY {ROLE_PRIORITY_SQL}, r.role_code
    ) AS roles
FROM public.users u
WHERE u.is_active IS TRUE
  AND NOT EXISTS (
      SELECT 1 FROM public.user_roles ur JOIN public.roles r USING(role_id)
      WHERE ur.user_id=u.user_id AND r.role_code='ADMINISTRATOR'
  )
ORDER BY u.created_at DESC, lower(u.email) ASC, u.user_id ASC
LIMIT 100"""

_SYNTHETIC_TLDS = ('.test', '.invalid', '.example', '.localhost', '.local')
_SYNTHETIC_DOMAINS = {'example.com', 'example.org', 'example.net'}

KNOWN_ACCESS_ERRORS = {
    'USER_NOT_FOUND',
    'USER_ACCESS_CHANGED',
    'USER_ROLES_INVALID',
    'USER_REASON_REQUIRED',
    'CANNOT_REMOVE_OWN_ADMIN_ACCESS',
    'LAST_ACTIVE_ADMIN_REQUIRED',
    'ACTOR_NOT_ADMINISTRATOR',
}


class UserAccessError(ValueError):
    pass


def _is_synthetic_email(email: str | None) -> bool:
    if not email or '@' not in email:
        return True
    domain = email.strip().rpartition('@')[2].lower()
    return domain in _SYNTHETIC_DOMAINS or domain.endswith(_SYNTHETIC_TLDS)


def _effective_active_admin_ids(active_admin_rows) -> tuple[set, bool]:
    real_ids = {r['user_id'] for r in active_admin_rows if not _is_synthetic_email(r['email'])}
    if real_ids:
        return real_ids, True
    return {r['user_id'] for r in active_admin_rows}, False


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
        active_admins = await c.fetch(ACTIVE_ADMINS_SQL)
        candidate_rows = await c.fetch(ADMIN_CANDIDATES_SQL)
    effective_admin_ids, has_real_admins = _effective_active_admin_ids(active_admins)
    raw_candidates = [dict(r) for r in candidate_rows]
    real_candidates = [item for item in raw_candidates if not _is_synthetic_email(item.get('email'))]
    admin_candidates = real_candidates if (real_candidates or has_real_admins) else raw_candidates
    return {
        'items': [dict(r) for r in rows],
        'total': total,
        'offset': offset,
        'limit': limit,
        'available_roles': [dict(r) for r in roles],
        'active_admin_count': len(effective_admin_ids),
        'admin_candidates': admin_candidates,
    }


async def get_user(pool, user_id):
    async with pool.acquire() as c:
        row = await c.fetchrow('SELECT '+USER_FIELDS+' FROM public.users u WHERE u.user_id=$1',user_id)
    return dict(row) if row else None


async def update_access(pool, user_id, actor, *, is_active, roles, expected_updated_at, reason):
    roles = sorted(set(roles))
    async with pool.acquire() as c:
        if not is_active or 'ADMINISTRATOR' not in roles:
            active_admins = await c.fetch(ACTIVE_ADMINS_SQL)
            effective_admin_ids, _ = _effective_active_admin_ids(active_admins)
            if user_id in effective_admin_ids and len(effective_admin_ids) <= 1:
                raise UserAccessError('LAST_ACTIVE_ADMIN_REQUIRED')
        try:
            await c.execute('SELECT admin_ops.update_user_access($1,$2,$3,$4,$5,$6)',
                user_id,actor,is_active,roles,expected_updated_at,reason)
        except asyncpg.RaiseError as exc:
            code=str(exc).splitlines()[0]
            if code not in KNOWN_ACCESS_ERRORS:raise
            raise UserAccessError(code) from None
    return await get_user(pool,user_id)


async def handover_admin(
    pool,
    user_id,
    actor,
    *,
    replacement_user_id,
    is_active,
    roles,
    expected_updated_at,
    reason,
):
    roles = sorted(set(roles))
    clean_reason = reason.strip()
    if 'ADMINISTRATOR' in roles:
        raise UserAccessError('USER_ROLES_INVALID')
    if replacement_user_id == user_id:
        raise UserAccessError('REPLACEMENT_ADMIN_REQUIRED')
    async with pool.acquire() as c:
        async with c.transaction():
            target_row = await c.fetchrow('SELECT '+USER_FIELDS+' FROM public.users u WHERE u.user_id=$1', user_id)
            if target_row is None:
                raise UserAccessError('USER_NOT_FOUND')
            if 'ADMINISTRATOR' not in (target_row['roles'] or []):
                raise UserAccessError('TARGET_NOT_ADMINISTRATOR')
            replacement_row = await c.fetchrow(
                'SELECT '+USER_FIELDS+' FROM public.users u WHERE u.user_id=$1',
                replacement_user_id,
            )
            if replacement_row is None:
                raise UserAccessError('REPLACEMENT_USER_NOT_FOUND')
            if not replacement_row['is_active']:
                raise UserAccessError('REPLACEMENT_USER_INACTIVE')
            if 'ADMINISTRATOR' in (replacement_row['roles'] or []):
                raise UserAccessError('REPLACEMENT_ALREADY_ADMIN')
            if not _is_synthetic_email(target_row['email']) and _is_synthetic_email(replacement_row['email']):
                raise UserAccessError('REPLACEMENT_ADMIN_REQUIRED')
            promote_note = f"Bổ nhiệm làm Quản trị viên thay thế cho {target_row['email']}: {clean_reason}"[:1000]
            demote_note = f"Hủy quyền Quản trị viên sau khi bàn giao cho {replacement_row['email']}: {clean_reason}"[:1000]
            effective_actor = replacement_user_id if user_id == actor else actor
            try:
                await c.execute(
                    'SELECT admin_ops.update_user_access($1,$2,$3,$4,$5,$6)',
                    replacement_user_id,
                    actor,
                    True,
                    ['ADMINISTRATOR'],
                    replacement_row['updated_at'],
                    promote_note,
                )
                await c.execute(
                    'SELECT admin_ops.update_user_access($1,$2,$3,$4,$5,$6)',
                    user_id,
                    effective_actor,
                    is_active,
                    roles,
                    expected_updated_at,
                    demote_note,
                )
            except asyncpg.RaiseError as exc:
                code = str(exc).splitlines()[0]
                if code not in KNOWN_ACCESS_ERRORS:
                    raise
                raise UserAccessError(code) from None
    return {
        'user': await get_user(pool, user_id),
        'replacement_admin': await get_user(pool, replacement_user_id),
    }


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
