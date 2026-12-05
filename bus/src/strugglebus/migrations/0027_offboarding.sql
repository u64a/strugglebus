-- The trail of a worker host's removal (B-30a). The design is
-- worker-host/docs/host-offboarding.md, sections 2, 3 and 5.
--
-- The App's Remove screen starts a record and then records each step of the
-- removal, and its end. Every entry is also stored as a security event for
-- the SIEM feed, but events age out after thirty days and a removal is audit
-- history, so the record and its whole trail are kept here, where nothing
-- ages them out. A trail entry is never changed or deleted; a record is
-- never deleted, and once finished it stays finished.
--
-- Every value is one of the bus's checked fields (names, ids, serials, fixed
-- codes), never free text and never a credential.
--
-- Rollback: back up and stop the service. Drop the triggers, index and two
-- tables below, then set `PRAGMA user_version = 26`. Rolling back loses every
-- removal record; the security events of the last thirty days keep a copy.
-- Nothing else refers to these tables.

CREATE TABLE offboarding_records (
    record_id     TEXT PRIMARY KEY CHECK (length(record_id) = 36),
    host_name     TEXT NOT NULL CHECK (length(host_name) BETWEEN 1 AND 64),
    mode          TEXT NOT NULL CHECK (mode IN ('normal', 'lost')),
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    -- How many discarded-folder summaries the record holds, and whether one
    -- more was refused because it held the most it may.
    unsaved_count INTEGER NOT NULL DEFAULT 0 CHECK (unsaved_count BETWEEN 0 AND 32),
    truncated     INTEGER NOT NULL DEFAULT 0 CHECK (truncated IN (0, 1))
);

CREATE INDEX idx_offboarding_records_host ON offboarding_records (host_name, started_at);

CREATE TRIGGER offboarding_records_no_delete
BEFORE DELETE ON offboarding_records
BEGIN
    SELECT RAISE(ABORT, 'a removal record is never deleted');
END;

CREATE TRIGGER offboarding_records_identity_immutable
BEFORE UPDATE ON offboarding_records
WHEN new.record_id <> old.record_id
  OR new.host_name <> old.host_name
  OR new.mode <> old.mode
  OR new.started_at <> old.started_at
  OR (old.finished_at IS NOT NULL AND new.finished_at IS NOT old.finished_at)
  OR new.unsaved_count < old.unsaved_count
  OR new.truncated < old.truncated
BEGIN
    SELECT RAISE(ABORT, 'a removal record only moves forward');
END;

CREATE TABLE offboarding_trail (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id    TEXT NOT NULL REFERENCES offboarding_records(record_id) ON DELETE RESTRICT,
    event_id     TEXT NOT NULL UNIQUE CHECK (length(event_id) = 36),
    type         TEXT NOT NULL
        CHECK (type IN ('offboarding-started', 'offboarding-step', 'offboarding-finished')),
    fields       TEXT NOT NULL CHECK (json_valid(fields) AND length(fields) <= 8192),
    actor_id     TEXT NOT NULL CHECK (length(actor_id) BETWEEN 1 AND 256),
    recorded_at  TEXT NOT NULL
);

CREATE INDEX idx_offboarding_trail_record ON offboarding_trail (record_id, seq);

CREATE TRIGGER offboarding_trail_no_update
BEFORE UPDATE ON offboarding_trail
BEGIN
    SELECT RAISE(ABORT, 'the removal trail is append-only');
END;

CREATE TRIGGER offboarding_trail_no_delete
BEFORE DELETE ON offboarding_trail
BEGIN
    SELECT RAISE(ABORT, 'the removal trail is append-only');
END;
