-- =============================================================================
-- AUra — PostgreSQL initialisation.
--
-- Runs once, on first container start, before the API ever connects.
-- Creates the separate test database and enables pgvector in both.
--
-- Note: CREATE EXTENSION is also performed by Alembic migration 0001 so that a
-- deployment against a managed database (RDS) that did not run this script
-- still gets the extension. Both use IF NOT EXISTS and are idempotent.
-- =============================================================================

-- Dedicated test database. Integration tests refuse to run against a URL whose
-- database name does not contain "test", so this name is load-bearing.
CREATE DATABASE aura_test OWNER aura;

\connect aura
CREATE EXTENSION IF NOT EXISTS vector;

\connect aura_test
CREATE EXTENSION IF NOT EXISTS vector;
