-- Additive-only migration: retain primary-key candidate evidence and
-- distinguish null, empty and whitespace-only values in stored column stats.
ALTER TABLE "dataset_columns"
  ADD COLUMN "pk_candidate_evidence" JSONB;

ALTER TABLE "column_statistics"
  ADD COLUMN "non_missing_count" INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN "empty_string_count" INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN "whitespace_only_count" INTEGER NOT NULL DEFAULT 0;
