package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"os"
	"recon/contracts"
	"recon/internal/auth"
	"recon/internal/cases"
	"recon/internal/config"
	"recon/internal/delivery"
	"recon/internal/domain"
	"recon/internal/publish"
	"recon/internal/schedule"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

type body struct {
	Scope    string       `json:"scope_id"`
	Reason   string       `json:"reason"`
	Config   *config.Rule `json:"config"`
	Grant    *grant       `json:"grant"`
	Version  int64        `json:"version"`
	Snapshot int64        `json:"snapshot_id"`
	Current  int64        `json:"expected_current_report_id"`
	Digest   string       `json:"digest"`
	Date     string       `json:"business_date"`
	Mode     string       `json:"mode"`
	Preview  int64        `json:"preview_id"`
	Action   string       `json:"action"`
	Assignee string       `json:"assignee"`
	Delivery int64        `json:"delivery_id"`
	Report   int64        `json:"report_id"`
}

var safeKey = regexp.MustCompile("^[A-Za-z0-9._:-]{1,128}$")

type Server struct {
	DB     *pg.DB
	mu     sync.Mutex
	minute int64
	logins int
}

func New(d *pg.DB) *http.ServeMux {
	mux := http.NewServeMux()
	s := &Server{DB: d}
	for pattern, op := range contracts.Operations {
		mux.HandleFunc(pattern, func(w http.ResponseWriter, r *http.Request) { s.handle(w, r, strings.Split(pattern, "/v1/")[1], op) })
	}
	return mux
}
func respond(w http.ResponseWriter, req string, status int, m pg.Object) {
	if m == nil {
		m = pg.Object{}
	}
	if _, ok := m["request_id"]; !ok {
		m["request_id"] = req
	}
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(m)
}
func problem(e error) pg.Problem {
	var p pg.Problem
	if errors.As(e, &p) {
		return p
	}
	if errors.Is(e, pgx.ErrNoRows) {
		return pg.Missing
	}
	var pe *pgconn.PgError
	if errors.As(e, &pe) {
		if pe.Code == "23505" {
			return pg.Conflict
		}
		if strings.HasPrefix(pe.Code, "22") || strings.HasPrefix(pe.Code, "23") {
			return pg.Invalid
		}
		slog.Error("sql_failure", "sqlstate", pe.Code)
	}
	var max *http.MaxBytesError
	if errors.As(e, &max) || errors.Is(e, storage.ErrLimit) {
		return pg.Problem{Status: 413, Code: "TOO_LARGE"}
	}
	return pg.Problem{Status: 503, Code: "DEPENDENCY"}
}

var bad = pg.Problem{Status: 400, Code: "BAD_REQUEST"}

func decode(r *http.Request, fields string, dst any) error {
	b, e := io.ReadAll(io.LimitReader(r.Body, (2<<20)+1))
	if e != nil {
		return e
	}
	if len(b) > 2<<20 {
		return storage.ErrLimit
	}
	var m map[string]json.RawMessage
	if config.Decode(b, dst) != nil || json.Unmarshal(b, &m) != nil {
		return bad
	}
	for k, v := range m {
		if !strings.Contains(" "+fields+" ", " "+k+" ") || string(v) == "null" {
			return bad
		}
	}
	for _, k := range strings.Fields(fields) {
		if _, ok := m[k]; !ok && k != "config" && k != "grant" && k != "assignee" {
			return bad
		}
	}
	return nil
}

// Never let URL.Query discard malformed pairs or silently pick one of two
// scopes. Both the API and the router use the generated operation register.
func requestQuery(raw string, op contracts.Operation) (url.Values, error) {
	if len(raw) > 8192 {
		return nil, bad
	}
	q, err := url.ParseQuery(raw)
	if err != nil {
		return nil, bad
	}
	for name, values := range q {
		if _, ok := op.Query[name]; !ok || len(values) != 1 || !utf8.ValidString(values[0]) || strings.ContainsRune(values[0], 0) {
			return nil, bad
		}
	}
	for name, required := range op.Query {
		if required && q.Get(name) == "" {
			return nil, bad
		}
	}
	if q.Has("business_date") && !domain.BusinessDate(q.Get("business_date")) {
		return nil, bad
	}
	return q, nil
}

func (s *Server) loginAllowed() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	m := time.Now().Unix() / 60
	if s.minute != m {
		s.minute = m
		s.logins = 0
	}
	s.logins++
	return s.logins <= 90
}
func (s *Server) handle(w http.ResponseWriter, r *http.Request, path string, op contracts.Operation) {
	started := time.Now()
	var failed bool
	if path != "uploads" && path != "reports/{id}/download" {
		defer func() {
			if !failed && time.Since(started) >= 2*time.Second {
				s.observe("request_slow", path, started, nil)
			}
		}()
	}
	d := s.DB
	ctx := r.Context()
	q, queryErr := requestQuery(r.URL.RawQuery, op)
	req := r.Header.Get("X-Request-ID")
	if !safeKey.MatchString(req) {
		req = pg.Token()
	}
	w.Header().Set("X-Request-ID", req)
	var u string
	scope := q.Get("scope_id")
	fail := func(e error) {
		failed = true
		p := problem(e)
		if p.Status == http.StatusServiceUnavailable {
			s.observe("request_failed", path, started, e)
		}
		if p.Status == 403 || p.Status == 401 {
			auditCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
			defer cancel()
			if er := d.Tx(auditCtx, func(t pgx.Tx) error {
				return pg.Audit(auditCtx, t, scope, u, req, "DENIED", pg.Object{"operation": path, "code": p.Code})
			}); er != nil {
				slog.Error("audit_failed", "request_id", req)
			}
		}
		respond(w, req, p.Status, pg.Object{"code": p.Code, "message": http.StatusText(p.Status), "retryable": p.Status == 503})
	}
	// ServeMux also matches HEAD against a GET route. A header-only
	// request cannot be a delivery and must never record a download.
	if r.Method == http.MethodHead && path == "reports/{id}/download" {
		w.Header().Set("Allow", http.MethodGet)
		fail(pg.Problem{Status: http.StatusMethodNotAllowed, Code: "METHOD_NOT_ALLOWED"})
		return
	}
	if queryErr != nil || len(r.Header.Values("Authorization")) > 1 || len(r.Header.Values("Idempotency-Key")) > 1 || len(r.Header.Values("X-Request-ID")) > 1 {
		fail(bad)
		return
	}
	if path == "sessions" {
		if !s.loginAllowed() {
			fail(pg.Problem{Status: 429, Code: "LOGIN_THROTTLED"})
			return
		}
		var a struct {
			Username string `json:"username"`
			Password string `json:"password"`
		}
		if e := decode(r, op.Fields, &a); e != nil {
			fail(e)
			return
		}
		if !config.ID.MatchString(a.Username) {
			fail(auth.Unauthorized)
			return
		}
		out, e := auth.Login(ctx, d, a.Username, a.Password, req)
		if e != nil {
			fail(e)
			return
		}
		respond(w, req, 200, out)
		return
	}
	token, ok := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
	if !ok || len(token) != 64 {
		fail(auth.Unauthorized)
		return
	}
	raw := r.PathValue("id")
	var id int64
	var e error
	if path == "requests/{id}" && !safeKey.MatchString(raw) {
		fail(bad)
		return
	}
	if raw != "" && path != "requests/{id}" {
		id, e = strconv.ParseInt(raw, 10, 64)
		if e != nil || id < 1 {
			fail(bad)
			return
		}
	}
	writing := r.Method == "POST"
	key := r.Header.Get("Idempotency-Key")
	var b body
	if writing {
		if !safeKey.MatchString(key) {
			fail(bad)
			return
		}
		if path != "uploads" {
			if e = decode(r, op.Fields, &b); e != nil {
				fail(e)
				return
			}
			scope = b.Scope
			if strings.Contains(op.Fields, "business_date") && !domain.BusinessDate(b.Date) {
				fail(bad)
				return
			}
			if strings.Contains(op.Fields, "reason") && (len(strings.TrimSpace(b.Reason)) == 0 || len(b.Reason) > 2000) {
				fail(pg.Invalid)
				return
			}
		}
	}
	if path != "me" && path != "sessions/current" && !config.ID.MatchString(scope) {
		fail(bad)
		return
	}
	authorize := func(t pgx.Tx) error {
		user, e := auth.Identity(ctx, t, token)
		if e != nil {
			return e
		}
		u = user
		if path == "me" || path == "sessions/current" {
			return nil
		}
		role := op.Roles
		if path == "uploads" {
			if q.Get("source") != "A" && q.Get("source") != "B" {
				return bad
			}
			role = "SOURCE_" + q.Get("source")
		}
		return auth.Require(ctx, t, u, scope, role)
	}
	if path == "reports/{id}/download" {
		s.download(ctx, w, req, scope, id, authorize, &u, fail)
		return
	}
	var file uploaded
	if path == "uploads" {
		if e = d.Tx(ctx, func(t pgx.Tx) error {
			if err := authorize(t); err != nil {
				return err
			}
			return d.Active(ctx, t, scope)
		}); e != nil {
			fail(e)
			return
		}
		file, e = receive(d, r)
		if e != nil {
			fail(e)
			return
		}
		defer os.Remove(file.temp)
	}
	operation := r.Method + " " + r.URL.Path
	digest := pg.Hash(pg.JSON(b) + q.Encode() + file.hash)
	status := 200
	if path == "replay-requests" && writing {
		status = 202
	}
	var out pg.Object
	lookup := func(t pgx.Tx) error {
		var saved string
		e := t.QueryRow(ctx, `select digest,response,status from api_idempotency where actor=$1 and scope_id=$2 and operation=$3 and key=$4`, u, scope, operation, key).Scan(&saved, &out, &status)
		if e == nil {
			if saved != digest {
				return pg.Problem{Status: 409, Code: "IDEMPOTENCY_CONFLICT"}
			}
			return nil
		}
		return e

	}
	if path == "candidates/{id}/approve" {
		// Check replay before re-reading a historical file. Authorization is always live.
		e = d.Tx(ctx, func(t pgx.Tx) error {
			if er := authorize(t); er != nil {
				return er
			}
			return lookup(t)
		})
		if e == nil {
			respond(w, req, status, out)
			return
		}
		if !errors.Is(e, pgx.ErrNoRows) {
			fail(e)
			return
		}
		if e = s.checkArtifact(ctx, authorize, scope, id, b.Digest); e != nil {
			fail(e)
			return
		}
	}
	e = d.Tx(ctx, func(t pgx.Tx) error {
		if e := authorize(t); e != nil {
			return e
		}
		if path == "me" {
			out, e = auth.Me(ctx, t, u)
			return e
		}
		if path == "sessions/current" {
			if e := pg.One(ctx, t, "update session set revoked=true where token_hash=$1", pg.Hash(token)); e != nil {
				return e
			}
			return pg.Audit(ctx, t, "", u, req, "LOGOUT", pg.Object{})
		}
		if !writing {
			var er error
			out, er = read(ctx, t, d, u, scope, path, raw, id, q)
			return er
		}
		if _, e := t.Exec(ctx, `select pg_advisory_xact_lock(hashtextextended($1,0))`, pg.JSON([]string{u, scope, operation, key})); e != nil {
			return e
		}
		e := lookup(t)
		if !errors.Is(e, pgx.ErrNoRows) {
			return e
		}
		if !strings.HasPrefix(path, "config-versions") && path != "alerts/{id}/ack" {
			if e = d.Active(ctx, t, scope); e != nil {
				return e
			}
		}
		if path == "uploads" {
			out, e = file.register(ctx, t, u)
			if errors.Is(e, sealedUpload) {
				status = sealedUpload.Status
				out = pg.Object{"code": sealedUpload.Code, "retryable": false, "message": "已完成登记的版本不能追加文件"}
				e = nil
			} else if errors.Is(e, pg.Conflict) {
				status = 409
				out = pg.Object{"code": "VERSION_CONFLICT", "retryable": false, "message": "同版本内容不同"}
				e = nil
			}
		} else {
			out, e = write(ctx, t, path, u, id, b)
		}
		if e != nil {
			return e
		}
		out["request_id"] = req
		if _, e = t.Exec(ctx, `insert into api_idempotency(actor,scope_id,operation,key,digest,request_id,response,status) values($1,$2,$3,$4,$5,$6,$7::jsonb,$8)`, u, scope, operation, key, digest, req, pg.JSON(out), status); e != nil {
			return e
		}
		return pg.Audit(ctx, t, scope, u, req, operation, pg.Object{"id": id, "result_id": out["id"], "version": b.Version, "reason": b.Reason, "action": b.Action, "status": status})
	})
	if e != nil {
		fail(e)
		return
	}
	respond(w, req, status, out)
}
func write(ctx context.Context, t pgx.Tx, path, u string, id int64, b body) (pg.Object, error) {
	s := b.Scope
	binding := publish.Binding{ID: id, Snapshot: b.Snapshot, Current: b.Current, Version: b.Version, Digest: b.Digest, Reason: b.Reason}
	switch path {
	case "config-versions", "config-versions/{id}/approve":
		return policy(ctx, t, u, b, id)
	case "alerts/{id}/ack":
		e := pg.One(ctx, t, `update alert set state='ACKNOWLEDGED',actor=$3,version=version+1 where id=$1 and scope_id=$2 and state='OPEN' and version=$4`, id, s, u, b.Version)
		return pg.Object{"id": id, "state": "ACKNOWLEDGED"}, e
	case "alerts/{id}/resolve":
		return resolveAlert(ctx, t, s, u, binding)
	case "batches/{id}/cancel":
		return schedule.Cancel(ctx, t, s, id, b.Version)
	case "replay-previews", "replay-requests", "replay-requests/{id}/approve":
		step := map[string]string{"replay-previews": "preview", "replay-requests": "request", "replay-requests/{id}/approve": "approve"}[path]
		return schedule.Request(ctx, t, s, u, step, schedule.Replay{Mode: b.Mode, Date: b.Date, Reason: b.Reason, Preview: b.Preview, Current: b.Current, Snapshot: b.Snapshot, Version: b.Version, ID: id})
	case "cases/{id}/events":
		return cases.Event(ctx, t, s, u, id, b.Version, b.Action, b.Assignee, b.Reason)
	case "candidates/{id}/approve", "candidates/{id}/reject":
		return publish.Decide(ctx, t, s, u, binding, strings.HasSuffix(path, "approve"))
	case "reports/{id}/withdrawals", "withdrawals/{id}/approve":
		return publish.Withdraw(ctx, t, s, u, binding, strings.HasPrefix(path, "withdrawals"))
	case "receipts":
		return delivery.Receipt(ctx, t, s, u, b.Report, b.Delivery)
	}
	return nil, pg.Missing
}
