-- FastAPI back end (web/backend): a job keeps the name of its runner and its parameters, so that a second
-- invocation of the Vercel function (POST /api/internal/jobs/:id/run) can run it after the 202 answer.
-- To apply once on an existing Supabase project (SQL editor). New projects: schema.sql already has it.
alter table public.jobs add column if not exists input jsonb;
