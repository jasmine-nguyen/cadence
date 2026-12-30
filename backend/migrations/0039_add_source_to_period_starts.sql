-- Where each period start came from ('app': logged by hand, 'health': read from Apple Health), and whether her
-- starts come from Apple Health now (users.period_source, one setting for all her phones). Older rows and the old
-- code's inserts get 'app'. Health data: never print or log a row, and keep its dates out of errors.
ALTER TABLE period_starts ADD COLUMN source TEXT NOT NULL DEFAULT 'app' CHECK (source IN ('app', 'health'));
ALTER TABLE users ADD COLUMN period_source TEXT NOT NULL DEFAULT 'app' CHECK (period_source IN ('app', 'health'));
