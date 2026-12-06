-- Optional additive columns for second-reviewer adjudication on evaluation runs.
-- Runtime code also supports unmigrated schemas by storing review metadata in summary jsonb.
ALTER TABLE research_metrics.eval_runs ADD COLUMN IF NOT EXISTS second_reviewer text;
ALTER TABLE research_metrics.eval_runs ADD COLUMN IF NOT EXISTS adjudication jsonb NOT NULL DEFAULT '{}'::jsonb;
