-- Version 1 used -1 for "not recorded"; zero was a genuine observation.
-- Version 2 has SQL NULL and labels each ticket's intake channel.
UPDATE work_orders SET labor_minutes = NULL WHERE labor_minutes = -1;
ALTER TABLE work_orders ADD COLUMN intake TEXT NOT NULL DEFAULT 'paper';
