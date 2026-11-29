-- Ausgangs-Warteschlange, Änderungen, Rollen, Sitzungen, Lebenszeichen, Audit-Härtung.

CREATE TABLE outbox (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   text NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('sms', 'email', 'webhook')),
    payload     bytea,
    status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed')),
    attempts    integer NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    created_at  timestamptz NOT NULL DEFAULT now(),
    last_error  text NOT NULL DEFAULT ''
);
CREATE INDEX outbox_due ON outbox (tenant_id, status, next_try_at);
ALTER TABLE outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON outbox
    USING (tenant_id = current_setting('app.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
GRANT SELECT, INSERT, UPDATE, DELETE ON outbox TO cofon_app;

ALTER TABLE orders DROP CONSTRAINT orders_status_check;
ALTER TABLE orders ADD CONSTRAINT orders_status_check
    CHECK (status IN ('open', 'cancelled', 'replaced'));
ALTER TABLE reservations DROP CONSTRAINT reservations_status_check;
ALTER TABLE reservations ADD CONSTRAINT reservations_status_check
    CHECK (status IN ('open', 'cancelled', 'replaced'));
ALTER TABLE reservations ADD COLUMN sms_consent boolean NOT NULL DEFAULT false;

ALTER TABLE tenant_state ADD COLUMN expires_at timestamptz;

ALTER TABLE admin_users ADD COLUMN role text NOT NULL DEFAULT 'owner'
    CHECK (role IN ('owner', 'support'));
ALTER TABLE admin_users ADD COLUMN session_version integer NOT NULL DEFAULT 1;

-- Lebenszeichen der Dienste (keine personenbezogenen Daten).
CREATE TABLE heartbeats (
    name text PRIMARY KEY,
    at   timestamptz NOT NULL
);
GRANT SELECT, INSERT, UPDATE, DELETE ON heartbeats TO cofon_app;

-- Härtung: Funktion mit Eigentümerrechten darf keine temporären Objekte sehen.
CREATE OR REPLACE FUNCTION public.audit_append(
    p_tenant text, p_actor text, p_action text, p_detail text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_prev bytea;
    v_at timestamptz := clock_timestamp();
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('audit:' || p_tenant));
    SELECT hash INTO v_prev FROM public.audit_log
        WHERE tenant_id = p_tenant ORDER BY seq DESC LIMIT 1;
    v_prev := coalesce(v_prev, ''::bytea);
    INSERT INTO public.audit_log (tenant_id, at, actor, action, detail, prev_hash, hash)
    VALUES (p_tenant, v_at, p_actor, p_action, p_detail, v_prev,
            public.audit_hash(v_prev, p_tenant, v_at, p_actor, p_action, p_detail));
END $$;

DO $$ BEGIN
    EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
