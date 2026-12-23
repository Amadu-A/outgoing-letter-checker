-- app/infra/001.sql
-- Начальная схема проекта. Снимок проверки и события фиксируются в одной транзакции.
CREATE TABLE organizations (code text PRIMARY KEY, name text NOT NULL, aliases jsonb NOT NULL);
CREATE TABLE templates (
 id text PRIMARY KEY, code text UNIQUE NOT NULL REFERENCES organizations,
 active text, revision integer NOT NULL DEFAULT 1
);
CREATE TABLE versions (
 id text PRIMARY KEY, template text NOT NULL REFERENCES templates,
 sha text NOT NULL, payload jsonb NOT NULL, audit jsonb NOT NULL,
 created timestamptz NOT NULL DEFAULT now(), UNIQUE(template,sha)
);
ALTER TABLE templates ADD FOREIGN KEY (active) REFERENCES versions;
CREATE TABLE rule_sets (
 id text PRIMARY KEY, version text NOT NULL REFERENCES versions,
 rules jsonb NOT NULL, draft boolean NOT NULL, created timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE template_events (
 id bigserial PRIMARY KEY, version text NOT NULL REFERENCES versions, action text NOT NULL,
 detail jsonb NOT NULL, created timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE checks (
 id text PRIMARY KEY, document text NOT NULL, payload jsonb NOT NULL,
 created timestamptz NOT NULL DEFAULT now(), expires timestamptz
);
CREATE INDEX checks_document ON checks(document,created DESC);
CREATE INDEX checks_expires ON checks(expires) WHERE expires IS NOT NULL;
CREATE TABLE receipts (
 client text NOT NULL, operation text NOT NULL, key uuid NOT NULL, fingerprint text NOT NULL,
 response jsonb NOT NULL, PRIMARY KEY(client,operation,key)
);
CREATE TABLE events (
 id bigserial PRIMARY KEY, check_id text NOT NULL REFERENCES checks, detail jsonb NOT NULL,
 created timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_check ON events(check_id,id);
CREATE TABLE jobs (
 id text PRIMARY KEY, check_id text NOT NULL REFERENCES checks, kind text NOT NULL,
 revision integer NOT NULL, available timestamptz NOT NULL DEFAULT now(),
 lease timestamptz, token text, attempts integer NOT NULL DEFAULT 0, sent timestamptz, done boolean NOT NULL DEFAULT false,
 UNIQUE(check_id,kind,revision)
);
CREATE INDEX jobs_pending ON jobs(available) WHERE NOT done;
CREATE TABLE workers (name text PRIMARY KEY, seen timestamptz NOT NULL);
