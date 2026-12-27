CREATE TABLE outbox(id bigserial PRIMARY KEY,report_id bigint NOT NULL REFERENCES report,recipient text NOT NULL,event_type text NOT NULL DEFAULT 'REPORT',
 state text NOT NULL DEFAULT 'PENDING' CHECK(state IN ('PENDING','SENT','FROZEN','UNKNOWN')),tries int NOT NULL DEFAULT 0,next_at timestamptz DEFAULT now(),
 created_at timestamptz DEFAULT now(),UNIQUE(report_id,recipient,event_type));
CREATE INDEX wait_send ON outbox(state,next_at,id);
CREATE TABLE delivery(id bigserial PRIMARY KEY,report_id bigint NOT NULL REFERENCES report,recipient text NOT NULL,
 state text NOT NULL DEFAULT 'AVAILABLE' CHECK(state IN ('AVAILABLE','ACKED','FROZEN','OVERDUE')),deadline timestamptz NOT NULL,created_at timestamptz DEFAULT now(),
 UNIQUE(report_id,recipient));
CREATE TABLE receipt(id bigserial PRIMARY KEY,delivery_id bigint NOT NULL UNIQUE REFERENCES delivery,created_at timestamptz DEFAULT now());
CREATE TABLE delivery_event(id bigserial PRIMARY KEY,delivery_id bigint NOT NULL REFERENCES delivery,action text NOT NULL,actor text NOT NULL,created_at timestamptz DEFAULT now());
