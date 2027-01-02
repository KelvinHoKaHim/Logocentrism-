-- Persist book descriptions extracted from the source file or a public catalog.
ALTER TABLE books ADD COLUMN IF NOT EXISTS description TEXT NULL;
ALTER TABLE books ADD COLUMN IF NOT EXISTS description_source TEXT NULL;
