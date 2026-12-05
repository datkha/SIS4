CREATE TABLE IF NOT EXISTS links (
    code varchar(8) COLLATE "C" PRIMARY KEY CHECK (code ~ '^[A-Za-z0-9]{8}$'),
    target_url text NOT NULL,
    owner_id bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz
);

-- A reservation and its final code are committed in the same transaction.
CREATE TABLE IF NOT EXISTS idempotency_keys (
    owner_id bigint NOT NULL,
    key varchar(128) NOT NULL,
    request_hash char(64) NOT NULL,
    code varchar(8) COLLATE "C" REFERENCES links(code),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '24 hours',
    PRIMARY KEY (owner_id, key)
);
CREATE INDEX IF NOT EXISTS idempotency_expiry_idx ON idempotency_keys(expires_at);

CREATE TABLE IF NOT EXISTS link_counters (
    code varchar(8) COLLATE "C" PRIMARY KEY REFERENCES links(code),
    redirects bigint NOT NULL DEFAULT 0 CHECK (redirects >= 0)
);
CREATE TABLE IF NOT EXISTS applied_batches (
    batch_id uuid PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS batch_expiry_idx ON applied_batches(applied_at);
