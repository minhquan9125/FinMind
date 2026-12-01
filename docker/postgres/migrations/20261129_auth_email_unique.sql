-- Authentication resolves an account by lower(email). Enforce the same
-- identity rule for inserts, including concurrent registration requests.
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_unique
    ON public.users (lower(email));
