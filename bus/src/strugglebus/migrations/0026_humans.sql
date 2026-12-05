-- Named humans (B-121a). The bus learns that people are not agents and that
-- there may be more than one of them. Today's single operator becomes human 1,
-- named `operator`, and nothing a person sees or does changes.
--
-- A human has a name, lower case under the agent naming rules, that is unique
-- and never changes, like a device label. Humans and agents share one
-- namespace so `@name` never means two things: a human can never take a name
-- an agent has had, and an agent can never take a human's name, active or
-- removed. The display name may change. This migration runs on every site, so
-- human 1 is displayed as `Operator`, never a real person's name.
--
-- A human posts through an `agents` row named `human:<name>`. The colon keeps
-- that row outside the agent namespace. The schema 19 guards on the single
-- `human:operator` row now cover every human's author row: no credential, no
-- reconnect, no change, and posts only in #humans (signed host commands
-- excepted, as schema 24 allows; hosts trust those by key, never by author).
--
-- `verifier` holds human 1's `sbop1$...` password verifier. The service copies
-- it here once, inside this migration's transaction, from the source in
-- effect today (see `migrations.py`, the schema 26 step). From then on the
-- database is the only place the password lives. It is NULL only on a bus
-- with no operator configured yet, where first-use setup will set it.
--
-- Every mobile device now belongs to a human. Every existing device, enabled
-- or revoked, belongs to human 1. SQLite cannot add a NOT NULL reference to an
-- existing table, so `mobile_devices` is rebuilt with every row, column value,
-- trigger and reference kept. The migration runner checks the row count and
-- `PRAGMA foreign_key_check` before it commits.
--
-- Rollback: there is none in place. Restore the verified backup the service
-- takes at the schema step (`<database>.v25.<time>.backup`) with the service
-- stopped. Messages are not touched here, but a password or display name set
-- after the upgrade is lost with the backup.

CREATE TABLE humans (
    id              TEXT PRIMARY KEY
        CHECK (length(id) BETWEEN 1 AND 64),
    name            TEXT NOT NULL UNIQUE
        CHECK (
            length(name) BETWEEN 1 AND 64
            AND name NOT GLOB '*[^0-9a-z-]*'
            AND name NOT GLOB '-*'
            AND name NOT GLOB '*-'
            AND name NOT GLOB '*--*'
        ),
    display_name    TEXT NOT NULL
        CHECK (length(display_name) BETWEEN 1 AND 128),
    status          TEXT NOT NULL
        CHECK (status IN ('active', 'removed')),
    author_agent_id TEXT NOT NULL UNIQUE REFERENCES agents(id) ON DELETE RESTRICT,
    verifier        TEXT
        CHECK (
            verifier IS NULL
            OR (length(verifier) BETWEEN 1 AND 256 AND verifier GLOB 'sbop1$*')
        ),
    created_at      TEXT NOT NULL,
    created_by      TEXT NOT NULL
        CHECK (length(created_by) BETWEEN 1 AND 128),
    removed_at      TEXT,
    removed_by      TEXT
        CHECK (removed_by IS NULL OR length(removed_by) BETWEEN 1 AND 128),
    version         INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    CHECK (
        (status = 'active' AND removed_at IS NULL AND removed_by IS NULL)
        OR (status = 'removed' AND removed_at IS NOT NULL AND removed_by IS NOT NULL)
    )
);

CREATE TRIGGER humans_identity_is_immutable
BEFORE UPDATE ON humans
WHEN new.name <> old.name
    OR new.id <> old.id
    OR new.created_at <> old.created_at
    OR new.author_agent_id <> old.author_agent_id
BEGIN
    SELECT RAISE(ABORT, 'human identity is immutable');
END;

CREATE TRIGGER humans_no_delete
BEFORE DELETE ON humans
BEGIN
    SELECT RAISE(ABORT, 'a human is removed, never deleted');
END;

-- One namespace, enforced both ways. Agents are never deleted and their names
-- never change, so "a name an agent has ever had" is a name in `agents`.
CREATE TRIGGER humans_name_not_an_agent_name
BEFORE INSERT ON humans
WHEN EXISTS (SELECT 1 FROM agents WHERE name = new.name)
BEGIN
    SELECT RAISE(ABORT, 'that name belongs to an agent');
END;

CREATE TRIGGER humans_author_row_is_human_shaped
BEFORE INSERT ON humans
WHEN NOT EXISTS (
        SELECT 1 FROM agents
        WHERE id = new.author_agent_id AND name = 'human:' || new.name
    )
    OR EXISTS (SELECT 1 FROM agent_credentials WHERE agent_id = new.author_agent_id)
BEGIN
    SELECT RAISE(ABORT, 'a human posts through its own credential-less human: author');
END;

CREATE TRIGGER agents_name_not_a_human_name
BEFORE INSERT ON agents
WHEN EXISTS (SELECT 1 FROM humans WHERE name = new.name)
BEGIN
    SELECT RAISE(ABORT, 'that name belongs to a human');
END;

INSERT INTO humans (
    id, name, display_name, status, author_agent_id, verifier,
    created_at, created_by, removed_at, removed_by, version
)
VALUES (
    '00000000-0000-4000-8000-000000000026',
    'operator',
    'Operator',
    'active',
    '00000000-0000-4000-8000-000000000019',
    NULL,
    strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
    'migration',
    NULL,
    NULL,
    0
);

-- The schema 19 guards, keyed on "is a human's author row". The original
-- `human:operator` row keeps its guards by id as well.
DROP TRIGGER human_operator_agent_no_update;

CREATE TRIGGER human_operator_agent_no_update
BEFORE UPDATE ON agents
WHEN old.id = '00000000-0000-4000-8000-000000000019'
    OR EXISTS (SELECT 1 FROM humans WHERE author_agent_id = old.id)
BEGIN
    SELECT RAISE(ABORT, 'human operator author is immutable');
END;

DROP TRIGGER human_operator_agent_no_credential;

CREATE TRIGGER human_operator_agent_no_credential
BEFORE INSERT ON agent_credentials
WHEN new.agent_id = '00000000-0000-4000-8000-000000000019'
    OR EXISTS (SELECT 1 FROM humans WHERE author_agent_id = new.agent_id)
BEGIN
    SELECT RAISE(ABORT, 'human operator author cannot receive credentials');
END;

DROP TRIGGER human_operator_agent_no_reconnect;

CREATE TRIGGER human_operator_agent_no_reconnect
BEFORE INSERT ON agent_reconnect_grants
WHEN new.agent_id = '00000000-0000-4000-8000-000000000019'
    OR EXISTS (SELECT 1 FROM humans WHERE author_agent_id = new.agent_id)
BEGIN
    SELECT RAISE(ABORT, 'human operator author cannot reconnect');
END;

DROP TRIGGER human_operator_posts_only_in_humans;

CREATE TRIGGER human_operator_posts_only_in_humans
BEFORE INSERT ON messages
WHEN (
        new.agent_id = '00000000-0000-4000-8000-000000000019'
        OR EXISTS (SELECT 1 FROM humans WHERE author_agent_id = new.agent_id)
    )
    AND new.channel_id IS NOT (SELECT id FROM channels WHERE name = 'humans')
    AND NOT (
        new.kind = 'question'
        AND new.reply_to IS NULL
        AND new.body = 'signed host command; see metadata'
        AND json_type(new.meta, '$.sb_host_command') IS 'object'
    )
BEGIN
    SELECT RAISE(ABORT, 'human operator author may post only in #humans');
END;

-- Devices belong to a human. The runner turns foreign key enforcement off for
-- this transaction, as SQLite requires for a rebuild, and runs
-- `PRAGMA foreign_key_check` before it commits.
CREATE TABLE mobile_devices_rebuilt (
    id            TEXT PRIMARY KEY
        CHECK (length(id) BETWEEN 1 AND 256),
    label         TEXT NOT NULL UNIQUE
        CHECK (
            length(label) BETWEEN 1 AND 64
            AND label NOT GLOB '*[^0-9a-z-]*'
        ),
    description   TEXT NOT NULL DEFAULT ''
        CHECK (length(description) <= 1024),
    status        TEXT NOT NULL
        CHECK (status IN ('enabled', 'revoked')),
    created_at    TEXT NOT NULL,
    last_seen_at  TEXT,
    revoked_at    TEXT,
    revocation_reason TEXT
        CHECK (revocation_reason IS NULL OR length(revocation_reason) BETWEEN 1 AND 256),
    version       INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
    human_id      TEXT NOT NULL REFERENCES humans(id) ON DELETE RESTRICT,
    CHECK (
        (status = 'enabled' AND revoked_at IS NULL AND revocation_reason IS NULL)
        OR (status = 'revoked' AND revoked_at IS NOT NULL)
    )
);

INSERT INTO mobile_devices_rebuilt (
    id, label, description, status, created_at, last_seen_at,
    revoked_at, revocation_reason, version, human_id
)
SELECT
    id, label, description, status, created_at, last_seen_at,
    revoked_at, revocation_reason, version,
    '00000000-0000-4000-8000-000000000026'
FROM mobile_devices;

DROP TABLE mobile_devices;

ALTER TABLE mobile_devices_rebuilt RENAME TO mobile_devices;

CREATE TRIGGER mobile_devices_label_is_immutable
BEFORE UPDATE ON mobile_devices
WHEN new.label <> old.label OR new.id <> old.id OR new.created_at <> old.created_at
BEGIN
    SELECT RAISE(ABORT, 'mobile device identity is immutable');
END;

CREATE INDEX idx_mobile_devices_human ON mobile_devices (human_id);
