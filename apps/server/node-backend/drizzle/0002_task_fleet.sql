ALTER TABLE tasks ADD COLUMN IF NOT EXISTS required_uavs integer NOT NULL DEFAULT 1 CHECK (required_uavs >= 1);
