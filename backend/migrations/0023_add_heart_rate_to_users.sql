-- Each person's lactate threshold and max heart rate (bpm): her watch steps' heart-rate bands and the coach's targets
-- (backend/workout_steps.py). Null until set by hand (backend/README.md). Without both, steps carry no heart-rate
-- target and the coach writes effort targets.
ALTER TABLE users ADD COLUMN lthr_bpm INTEGER CHECK (lthr_bpm BETWEEN 100 AND 220);
ALTER TABLE users ADD COLUMN max_hr_bpm INTEGER CHECK (max_hr_bpm BETWEEN 120 AND 230 AND max_hr_bpm > lthr_bpm);
-- Jas's values, the ones every band was built from so far. Changes nothing where her row doesn't exist.
UPDATE users SET lthr_bpm = 153, max_hr_bpm = 169 WHERE id = 'd95e34e8-9031-707a-8147-2f934cfad0f0';
