-- Adding and removing humans (B-121c). Additive: two new tables and two new
-- columns; nothing existing is rebuilt.
--
-- `human_invites`: a human invites another by name. The invite's secret is
-- shown once, in the response to the human who asked for it, and only its
-- SHA-256 (domain-separated, as the agent credentials are) is kept here. An
-- invite is pending until it is redeemed, revoked or past its time, and lives
-- at most 24 hours. Rows are never deleted: they are the record.
--
-- `human_removal_confirmations`: a second removal by the same human within
-- ten minutes must be confirmed. The first call stores a single-use
-- confirmation here; only a second call carrying it may remove.
--
-- `humans.removal_reason`: why a human was removed, in the remover's words.
--
-- `mobile_enrollments.human_id`: the human a device allowance belongs to.
-- Schema 26 kept it only in the `enrollment-issued` audit row; from now on
-- redemption reads this column, and the audit row stays as the record.
-- Existing allowances take their owner from that audit row, and the older
-- ones that have none are human 1's, as every device then was. SQLite cannot
-- add a NOT NULL reference to an existing table, so a trigger refuses a new
-- allowance without an owner.
--
-- Rollback: back up and stop the service. Drop the two tables, their indexes
-- and the trigger below, drop the columns `humans.removal_reason` and
-- `mobile_enrollments.human_id` (`ALTER TABLE ... DROP COLUMN`), then set
-- `PRAGMA user_version = 27`. Rolling back loses every invite; a person added
-- by one stays a human, and a removed person stays removed.

CREATE TABLE human_invites (
    id          TEXT PRIMARY KEY
        CHECK (length(id) = 26 AND id GLOB 'hin_*'),
    name        TEXT NOT NULL
        CHECK (
            length(name) BETWEEN 1 AND 64
            AND name NOT GLOB '*[^0-9a-z-]*'
            AND name NOT GLOB '-*'
            AND name NOT GLOB '*-'
            AND name NOT GLOB '*--*'
        ),
    secret_hash TEXT NOT NULL UNIQUE
        CHECK (length(secret_hash) = 64 AND secret_hash NOT GLOB '*[^0-9a-f]*'),
    created_by  TEXT NOT NULL REFERENCES humans(id) ON DELETE RESTRICT,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    status      TEXT NOT NULL
        CHECK (status IN ('pending', 'redeemed', 'revoked', 'expired')),
    redeemed_at TEXT,
    revoked_at  TEXT,
    CHECK (created_at < expires_at),
    CHECK (
        CAST(strftime('%s', expires_at) AS INTEGER)
            - CAST(strftime('%s', created_at) AS INTEGER) <= 86400
    ),
    CHECK (
        (status IN ('pending', 'expired') AND redeemed_at IS NULL AND revoked_at IS NULL)
        OR (status = 'redeemed' AND redeemed_at IS NOT NULL AND revoked_at IS NULL)
        OR (status = 'revoked' AND revoked_at IS NOT NULL AND redeemed_at IS NULL)
    )
);

CREATE INDEX idx_human_invites_creator ON human_invites (created_by, status);

-- An invite's binding never changes, it is never deleted, and once it has
-- left `pending` it stays where it went.
CREATE TRIGGER human_invites_only_move_forward
BEFORE UPDATE ON human_invites
WHEN new.id <> old.id
    OR new.name <> old.name
    OR new.secret_hash <> old.secret_hash
    OR new.created_by <> old.created_by
    OR new.created_at <> old.created_at
    OR new.expires_at <> old.expires_at
    OR (old.status <> 'pending' AND new.status <> old.status)
BEGIN
    SELECT RAISE(ABORT, 'an invite only moves forward');
END;

CREATE TRIGGER human_invites_no_delete
BEFORE DELETE ON human_invites
BEGIN
    SELECT RAISE(ABORT, 'an invite is never deleted');
END;

CREATE TABLE human_removal_confirmations (
    id           TEXT PRIMARY KEY CHECK (length(id) = 36),
    human_id     TEXT NOT NULL REFERENCES humans(id) ON DELETE RESTRICT,
    target_id    TEXT NOT NULL REFERENCES humans(id) ON DELETE RESTRICT,
    status       TEXT NOT NULL CHECK (status IN ('pending', 'consumed')),
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    consumed_at  TEXT,
    CHECK (created_at < expires_at),
    CHECK (
        (status = 'pending' AND consumed_at IS NULL)
        OR (status = 'consumed' AND consumed_at IS NOT NULL)
    )
);

ALTER TABLE humans ADD COLUMN removal_reason TEXT
    CHECK (removal_reason IS NULL OR length(removal_reason) BETWEEN 1 AND 256);

ALTER TABLE mobile_enrollments ADD COLUMN human_id TEXT REFERENCES humans(id);

UPDATE mobile_enrollments
SET human_id = COALESCE(
    (
        SELECT json_extract(audit.details_json, '$.human_id')
        FROM mobile_device_audit AS audit
        WHERE audit.event_type = 'enrollment-issued'
          AND json_extract(audit.details_json, '$.enrollment_id') = mobile_enrollments.id
          AND json_extract(audit.details_json, '$.human_id') IN (SELECT id FROM humans)
        ORDER BY audit.seq DESC LIMIT 1
    ),
    '00000000-0000-4000-8000-000000000026'
);

CREATE TRIGGER mobile_enrollments_have_an_owner
BEFORE INSERT ON mobile_enrollments
WHEN new.human_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'a device allowance belongs to a human');
END;
