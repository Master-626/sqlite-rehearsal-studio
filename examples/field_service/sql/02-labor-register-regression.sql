-- Deliberate data regression: coalescing an unknown duration invents a zero.
CREATE TABLE labor_register (
    order_id INTEGER PRIMARY KEY REFERENCES work_orders(id),
    minutes INTEGER CHECK (minutes >= 0)
);
INSERT INTO labor_register(order_id, minutes)
SELECT id, COALESCE(labor_minutes, 0) FROM work_orders;
ALTER TABLE work_orders DROP COLUMN labor_minutes;
CREATE INDEX slips_for_order ON time_slips(order_id);
