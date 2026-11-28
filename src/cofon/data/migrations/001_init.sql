-- Schema für CoFon. Personenbezogene Inhalte liegen nur verschlüsselt in "pii"/"content".

CREATE TABLE tenants (
    id          text PRIMARY KEY,
    dek_wrapped bytea NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tenant_state (
    tenant_id    text PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    sold_out     text[] NOT NULL DEFAULT '{}',
    wait_minutes integer,
    paused_until timestamptz
);

CREATE TABLE order_counters (
    tenant_id text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    day       date NOT NULL,
    last      integer NOT NULL,
    PRIMARY KEY (tenant_id, day)
);

CREATE TABLE orders (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    number         integer NOT NULL,
    status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'cancelled')),
    pickup_at      timestamptz NOT NULL,
    total_cents    integer NOT NULL,
    lines          jsonb NOT NULL,
    needs_callback boolean NOT NULL DEFAULT false,
    sms_consent    boolean NOT NULL DEFAULT false,
    phone_hmac     bytea NOT NULL,
    pii            bytea NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX orders_phone ON orders (tenant_id, phone_hmac);
CREATE INDEX orders_pickup ON orders (tenant_id, pickup_at);

CREATE TABLE reservations (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    at         timestamptz NOT NULL,
    party      integer NOT NULL,
    status     text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'cancelled')),
    phone_hmac bytea NOT NULL,
    pii        bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX reservations_at ON reservations (tenant_id, at);

CREATE TABLE tickets (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind       text NOT NULL,
    pii        bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE calls (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    started_at timestamptz NOT NULL,
    duration_s integer NOT NULL,
    outcome    text NOT NULL,
    sms_count  integer NOT NULL DEFAULT 0,
    llm_in     integer NOT NULL DEFAULT 0,
    llm_out    integer NOT NULL DEFAULT 0,
    cost_cents numeric(12, 3) NOT NULL DEFAULT 0
);
CREATE INDEX calls_started ON calls (tenant_id, started_at);

-- Summen ohne Personenbezug, bleiben für die Abrechnung über die Löschfrist hinaus.
CREATE TABLE usage_daily (
    tenant_id  text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    day        date NOT NULL,
    calls      integer NOT NULL DEFAULT 0,
    seconds    bigint NOT NULL DEFAULT 0,
    sms_count  integer NOT NULL DEFAULT 0,
    llm_in     bigint NOT NULL DEFAULT 0,
    llm_out    bigint NOT NULL DEFAULT 0,
    cost_cents numeric(14, 3) NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, day)
);

CREATE TABLE print_jobs (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    status     text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending', 'sent', 'printed', 'fallback')),
    content    bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    sent_at    timestamptz,
    printed_at timestamptz,
    attempts   integer NOT NULL DEFAULT 0
);
CREATE INDEX print_jobs_open ON print_jobs (tenant_id, status, created_at);

CREATE TABLE printer_status (
    tenant_id   text PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    last_poll   timestamptz,
    status_code text NOT NULL DEFAULT '',
    alerted     text NOT NULL DEFAULT ''
);

CREATE TABLE admin_users (
    username      text PRIMARY KEY,
    password_hash text NOT NULL,
    totp_secret   bytea NOT NULL,
    last_totp     bigint NOT NULL DEFAULT 0,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- Audit-Log: nur anhängen, Hash-Kette je Mandant.
CREATE TABLE audit_log (
    seq       bigserial PRIMARY KEY,
    tenant_id text NOT NULL,
    at        timestamptz NOT NULL,
    actor     text NOT NULL,
    action    text NOT NULL,
    detail    text NOT NULL,
    prev_hash bytea NOT NULL,
    hash      bytea NOT NULL
);

CREATE FUNCTION audit_hash(prev bytea, t text, at timestamptz, actor text, action text, detail text)
RETURNS bytea LANGUAGE sql IMMUTABLE AS $$
    SELECT sha256(prev || convert_to(
        concat_ws(chr(31), t, extract(epoch FROM at)::text, actor, action, detail), 'UTF8'))
$$;

CREATE FUNCTION audit_append(p_tenant text, p_actor text, p_action text, p_detail text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
    v_prev bytea;
    v_at timestamptz := clock_timestamp();
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('audit:' || p_tenant));
    SELECT hash INTO v_prev FROM audit_log WHERE tenant_id = p_tenant ORDER BY seq DESC LIMIT 1;
    v_prev := coalesce(v_prev, ''::bytea);
    INSERT INTO audit_log (tenant_id, at, actor, action, detail, prev_hash, hash)
    VALUES (p_tenant, v_at, p_actor, p_action, p_detail, v_prev,
            audit_hash(v_prev, p_tenant, v_at, p_actor, p_action, p_detail));
END $$;

-- Liefert die erste fehlerhafte Zeile oder NULL, wenn die Kette stimmt.
CREATE FUNCTION audit_verify(p_tenant text) RETURNS bigint LANGUAGE sql STABLE AS $$
    SELECT min(seq) FROM (
        SELECT seq, prev_hash, hash, tenant_id, at, actor, action, detail,
               lag(hash) OVER (ORDER BY seq) AS expected_prev
        FROM audit_log WHERE tenant_id = p_tenant
    ) c
    WHERE prev_hash <> coalesce(expected_prev, ''::bytea)
       OR hash <> audit_hash(prev_hash, tenant_id, at, actor, action, detail)
$$;

CREATE FUNCTION audit_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log ist unveränderlich';
END $$;

CREATE TRIGGER audit_no_change BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_immutable();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_immutable();

-- Mandantentrennung. current_setting ohne Wert ergibt NULL, dann ist nichts sichtbar.
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['tenant_state', 'order_counters', 'orders', 'reservations',
                             'tickets', 'calls', 'usage_daily', 'print_jobs', 'printer_status',
                             'audit_log'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'', true))
             WITH CHECK (tenant_id = current_setting(''app.tenant_id'', true))', t);
    END LOOP;
END $$;
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenants FOR SELECT
    USING (id = current_setting('app.tenant_id', true));
-- audit_append läuft mit den Rechten des Eigentümers; auch er braucht eine Regel.
CREATE POLICY audit_owner ON audit_log TO CURRENT_USER USING (true) WITH CHECK (true);
CREATE POLICY owner_all ON tenants TO CURRENT_USER USING (true) WITH CHECK (true);

-- Rechte der Anwendungsrolle: nur was gebraucht wird.
GRANT USAGE ON SCHEMA public TO cofon_app;
GRANT SELECT ON tenants, audit_log TO cofon_app;
GRANT SELECT, INSERT, UPDATE ON tenant_state, order_counters, usage_daily, printer_status
    TO cofon_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON orders, reservations, tickets, calls, print_jobs
    TO cofon_app;
GRANT SELECT, UPDATE ON admin_users TO cofon_app;
REVOKE ALL ON FUNCTION audit_append(text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_append(text, text, text, text) TO cofon_app;
