package auth

import (
	"context"
	"errors"
	"github.com/jackc/pgx/v5"
	"golang.org/x/crypto/bcrypt"
	"recon/internal/config"
	"recon/internal/store/pg"
	"strings"
)

type User struct {
	Username string   `json:"username"`
	Person   string   `json:"person"`
	Password string   `json:"password"`
	Roles    []string `json:"roles"`
}
type Seed struct {
	Scope string `json:"scope_id"`
	Mode  string `json:"mode"`
	Users []User `json:"users"`
}

func Bootstrap(ctx context.Context, d *pg.DB, b []byte) error {
	var seed Seed
	if config.Decode(b, &seed) != nil || !config.ID.MatchString(seed.Scope) || len(seed.Users) < 2 {
		return pg.Invalid
	}
	hashes := map[string]string{}
	for _, u := range seed.Users {
		if !config.ID.MatchString(u.Username) || !config.ID.MatchString(u.Person) || len(u.Password) < 14 || len(u.Password) > 72 || len(u.Roles) == 0 {
			return pg.Invalid
		}
		h, e := bcrypt.GenerateFromPassword([]byte(u.Password), 12)
		if e != nil {
			return e
		}
		hashes[u.Username] = string(h)
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		var frozen bool
		if err := t.QueryRow(ctx, "select frozen from system_gate for share").Scan(&frozen); err != nil {
			return err
		}
		if !frozen {
			return pg.Frozen
		}
		if _, e := t.Exec(ctx, "insert into scope(id,mode) values($1,$2)", seed.Scope, seed.Mode); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, "insert into source values ($1,'A'),($1,'B')", seed.Scope); e != nil {
			return e
		}
		for _, u := range seed.Users {
			if _, e := t.Exec(ctx, "insert into principal(username,person,hash,provision_mode) values($1,$2,$3,$4)", u.Username, u.Person, hashes[u.Username], seed.Mode); e != nil {
				return e
			}
			for _, r := range u.Roles {
				if seed.Mode == "SHADOW" && r == "RECIPIENT" {
					return pg.Invalid
				}
				if _, e := t.Exec(ctx, "insert into role_grant values($1,$2,$3)", u.Username, seed.Scope, r); e != nil {
					return e
				}
			}
		}
		if e := Governance(ctx, t, seed.Scope); e != nil {
			return e
		}
		return pg.Audit(ctx, t, seed.Scope, "system", pg.Token(), "BOOTSTRAP", pg.Object{"mode": seed.Mode})
	})
}

// Enroll creates one identity in an existing scope's environment. It cannot
// grant a role. The runtime user has no INSERT privilege on principal.
func Enroll(ctx context.Context, d *pg.DB, b []byte) error {
	var seed Seed
	if config.Decode(b, &seed) != nil || !config.ID.MatchString(seed.Scope) || len(seed.Users) != 1 {
		return pg.Invalid
	}
	u := seed.Users[0]
	if !config.ID.MatchString(u.Username) || !config.ID.MatchString(u.Person) || len(u.Roles) != 0 ||
		len(u.Password) < 14 || len(u.Password) > 72 || strings.TrimSpace(u.Password) != u.Password {
		return pg.Invalid
	}
	h, err := bcrypt.GenerateFromPassword([]byte(u.Password), 12)
	if err != nil {
		return err
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		var mode string
		if err := t.QueryRow(ctx, "select mode from scope where id=$1 for share", seed.Scope).Scan(&mode); err != nil {
			return err
		}
		if mode != seed.Mode {
			return pg.Invalid
		}
		if err := pg.One(ctx, t, `insert into principal(username,person,hash,provision_mode)
           values($1,$2,$3,$4) on conflict(username) do nothing`, u.Username, u.Person, string(h), mode); err != nil {
			return err
		}
		return pg.Audit(ctx, t, seed.Scope, "system", pg.Token(), "ENROLL", pg.Object{"username": u.Username, "mode": mode})
	})
}

var Unauthorized = pg.Problem{Status: 401, Code: "UNAUTHORIZED"}

func Identity(ctx context.Context, t pgx.Tx, token string) (string, error) {
	var u string
	e := t.QueryRow(ctx, `select p.username from session s join principal p using(username) where token_hash=$1 and p.enabled and not s.revoked and s.expires_at>clock_timestamp() for share of s`, pg.Hash(token)).Scan(&u)
	if errors.Is(e, pgx.ErrNoRows) {
		return "", Unauthorized
	}
	return u, e
}
func Require(ctx context.Context, t pgx.Tx, u, s, roles string) error {
	var ok bool
	e := t.QueryRow(ctx, `select exists(select 1 from role_grant join principal using(username)
	    where username=$1 and scope_id=$2 and enabled and ($3='' or role=any(string_to_array($3,','))))`, u, s, roles).Scan(&ok)
	if e != nil {
		return e
	}
	if !ok {
		return pg.Forbidden
	}
	return nil
}
func Independent(ctx context.Context, t pgx.Tx, u, v string) error {
	var ok bool
	e := t.QueryRow(ctx, `select $1::text<>$2::text and not exists(select 1 from principal x join principal y on lower(x.person)=lower(y.person) where x.username=$1 and y.username=$2)`, u, v).Scan(&ok)
	if e != nil {
		return e
	}
	if !ok {
		return pg.Forbidden
	}
	return nil
}
func Me(ctx context.Context, t pgx.Tx, u string) (pg.Object, error) {
	return pg.Get(ctx, t, `select username,jsonb_agg(jsonb_build_object('scope_id',scope_id,'role',role) order by scope_id,role) grants from role_grant where username=$1 group by username`, u)
}
func Login(ctx context.Context, d *pg.DB, u, password, req string) (pg.Object, error) {
	var hash string
	e := d.QueryRow(ctx, `select hash from principal p where username=$1 and enabled and coalesce(locked_until,now())<=now() and exists(select from role_grant g where g.username=p.username)`, u).Scan(&hash)
	if e != nil && !errors.Is(e, pgx.ErrNoRows) {
		return nil, e
	}
	valid := hash != "" && len(password) <= 72 && bcrypt.CompareHashAndPassword([]byte(hash), []byte(password)) == nil
	var out pg.Object
	e = d.Tx(ctx, func(t pgx.Tx) error {
		if !valid {
			if _, e := t.Exec(ctx, `update principal set failures=(failures+1)%5,locked_until=case when failures>=4 then now()+interval '5 minutes' else locked_until end where username=$1 and coalesce(locked_until,now())<=now()`, u); e != nil {
				return e
			}
			return pg.Audit(ctx, t, "", u, req, "LOGIN_DENIED", pg.Object{})
		}
		token := pg.Token()
		if e := pg.One(ctx, t, `update principal set failures=0,locked_until=null where username=$1 and hash=$2 and enabled and coalesce(locked_until,now())<=now()`, u, hash); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `insert into session(token_hash,username,expires_at) values($1,$2,now()+interval '30 minutes')`, pg.Hash(token), u); e != nil {
			return e
		}
		m, e := Me(ctx, t, u)
		if errors.Is(e, pgx.ErrNoRows) {
			return Unauthorized
		}
		if e != nil {
			return e
		}
		m["token"] = token
		out = m
		return pg.Audit(ctx, t, "", u, req, "LOGIN", pg.Object{})
	})
	if e == nil && !valid {
		return nil, Unauthorized
	}
	return out, e
}
func Rotate(ctx context.Context, d *pg.DB, u, password string) error {
	if len(password) < 14 || len(password) > 72 || strings.TrimSpace(password) != password {
		return pg.Invalid
	}
	h, e := bcrypt.GenerateFromPassword([]byte(password), 12)
	if e != nil {
		return e
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := pg.One(ctx, t, "update principal set hash=$2,locked_until=null,failures=0 where username=$1", u, string(h)); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, "update session set revoked=true where username=$1", u); e != nil {
			return e
		}
		return pg.Audit(ctx, t, "", "system", pg.Token(), "ROTATE", pg.Object{"username": u})
	})
}

func Governance(ctx context.Context, t pgx.Tx, scope string) error {
	var ready bool
	if e := t.QueryRow(ctx, `select exists(select 1 from role_grant a join principal p on p.username=a.username join role_grant b on a.scope_id=b.scope_id join principal q on b.username=q.username where a.scope_id=$1 and a.role='ADMIN' and b.role='REVIEWER' and lower(p.person)<>lower(q.person) and p.enabled and q.enabled) and not exists(select 1 from role_grant g join principal p using(username) where g.scope_id=$1 and g.role in ('SOURCE_A','SOURCE_B') group by lower(p.person) having count(distinct g.role)>1)`, scope).Scan(&ready); e != nil {
		return e
	}
	if !ready {
		return pg.Problem{Status: 409, Code: "GOVERNANCE_REQUIRED"}
	}
	return nil
}
