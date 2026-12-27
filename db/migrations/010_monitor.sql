CREATE TABLE recovery_point(point_key text PRIMARY KEY,created_at timestamptz NOT NULL DEFAULT now());
GRANT SELECT ON recovery_point TO recon_app,recon_read,recon_backup;
CREATE INDEX overdue_delivery ON delivery(deadline) WHERE state IN ('AVAILABLE','OVERDUE');
CREATE INDEX delivery_recipient ON delivery(recipient,id DESC);
CREATE INDEX audit_lookup ON audit_event(request_id);
CREATE INDEX expected_due ON expected_delivery(scope_id,arrival) WHERE state<>'VALIDATED';
