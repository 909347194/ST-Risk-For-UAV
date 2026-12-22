ALTER TABLE "tasks" ADD COLUMN IF NOT EXISTS "allowed_models" text[] DEFAULT '{}' NOT NULL;--> statement-breakpoint
ALTER TABLE "tasks" ADD COLUMN IF NOT EXISTS "required_sensors" jsonb DEFAULT '{}'::jsonb NOT NULL;--> statement-breakpoint
ALTER TABLE "uavs" ADD COLUMN IF NOT EXISTS "airframe_model" text;--> statement-breakpoint
ALTER TABLE "uavs" ADD COLUMN IF NOT EXISTS "sensors" jsonb DEFAULT '{}'::jsonb NOT NULL;