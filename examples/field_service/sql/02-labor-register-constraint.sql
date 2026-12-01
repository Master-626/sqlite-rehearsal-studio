-- Deliberate statement failure: one repair can have more than one time slip.
CREATE TABLE labor_register (
    order_id INTEGER PRIMARY KEY REFERENCES work_orders(id),
    minutes INTEGER CHECK (minutes >= 0)
);
INSERT INTO labor_register(order_id, minutes)
SELECT id, labor_minutes FROM work_orders;
ALTER TABLE work_orders DROP COLUMN labor_minutes;
CREATE UNIQUE INDEX slips_for_order ON time_slips(order_id);
