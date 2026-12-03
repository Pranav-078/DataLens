-- Preserve the complete ordered key mapping while retaining legacy first-column fields.
ALTER TABLE "inferred_relationships"
  ADD COLUMN "parent_column_ids" JSONB NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN "child_column_ids" JSONB NOT NULL DEFAULT '[]'::jsonb;

-- Backfill existing single-column relationships into the structured mapping.
UPDATE "inferred_relationships"
SET
  "parent_column_ids" = jsonb_build_array("parent_column_id"),
  "child_column_ids" = jsonb_build_array("child_column_id");
