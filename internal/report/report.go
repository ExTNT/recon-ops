// Package report seals attempt-scoped artifacts. Publication is a separate
// transaction. None of these files are directly accessible through static URLs.
package report

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/csv"
	"encoding/hex"
	"encoding/json"
	"errors"
	"hash"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"recon/internal/reconcile"
)

type Meta struct {
	ScopeID      string `json:"scope_id"`
	BusinessDate string `json:"business_date"`
	DirA         string `json:"-"`
	DirB         string `json:"-"`
	DigestA      string `json:"digest_a"`
	DigestB      string `json:"digest_b"`
	RuleVersion  string `json:"rule_version"`
	Build        string `json:"build"`
	AttemptID    string `json:"attempt_id"`
	SnapshotID   string `json:"snapshot_id"`
	Revision     int    `json:"revision"`
}
type Result struct {
	// Logical sort files, including the inputs still open during a merge.
	// Execution telemetry stays outside the business digest.
	SortPeakBytes int64               `json:"-"`
	Digest        string              `json:"digest"`
	ContentDigest string              `json:"content_digest"`
	Summary       reconcile.Summary   `json:"summary"`
	Controls      []reconcile.Control `json:"controls"`
}
type file struct {
	Name   string `json:"name"`
	SHA256 string `json:"sha256"`
	Size   int64  `json:"bytes"`
	Rows   int64  `json:"rows"`
}
type manifest struct {
	Meta
	GeneratedAt   string            `json:"generated_at"`
	ContentDigest string            `json:"content_digest"`
	Summary       reconcile.Summary `json:"summary"`
	Files         []file            `json:"files"`
}

const (
	differences = "differences.csv"
	controls    = "control-totals.csv"
	summary     = "summary.json"
	index       = "manifest.json"
)

func invalid() error { return &reconcile.Error{Code: "INVARIANT_FAILED"} }
func syncDir(dir string) error {
	f, e := os.Open(dir)
	if e != nil {
		return e
	}
	defer f.Close()
	return f.Sync()
}
func ensureDir(path string) error {
	if path == "/" || path == "." {
		return nil
	}
	parent := filepath.Dir(path)
	if e := ensureDir(parent); e != nil {
		return e
	}
	st, e := os.Lstat(path)
	if errors.Is(e, os.ErrNotExist) {
		if e = os.Mkdir(path, 0750); e != nil && !errors.Is(e, os.ErrExist) {
			return e
		}
		if e = syncDir(parent); e != nil {
			return e
		}
		st, e = os.Lstat(path)
	}
	if e != nil {
		return e
	}
	if !st.IsDir() {
		return &reconcile.Error{Code: "UNSAFE_PATH"}
	}
	return nil
}

type artifact struct {
	f    *os.File
	bw   *bufio.Writer
	h    hash.Hash
	name string
}

func start(dir, name string) (*artifact, error) {
	f, e := os.OpenFile(filepath.Join(dir, name), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if e != nil {
		return nil, e
	}
	h := sha256.New()
	return &artifact{f: f, h: h, bw: bufio.NewWriterSize(io.MultiWriter(f, h), 128<<10), name: name}, nil
}
func (a *artifact) seal(rows int64) (file, error) {
	if e := a.bw.Flush(); e != nil {
		return file{}, e
	}
	if e := a.f.Chmod(0440); e != nil {
		return file{}, e
	}
	if e := a.f.Sync(); e != nil {
		return file{}, e
	}
	stat, e := a.f.Stat()
	if e != nil {
		return file{}, e
	}
	return file{Name: a.name, SHA256: hex.EncodeToString(a.h.Sum(nil)), Size: stat.Size(), Rows: rows}, a.f.Close()
}
func save(dir, name string, v any) (file, error) {
	a, e := start(dir, name)
	if e != nil {
		return file{}, e
	}
	defer a.f.Close()
	if e = json.NewEncoder(a.bw).Encode(v); e != nil {
		return file{}, e
	}
	return a.seal(1)
}
func fields(t *reconcile.Trade) []string {
	if t == nil {
		return make([]string, 8)
	}
	return []string{t.SecurityID, t.Side, t.Quantity, t.AmountMinor, t.Currency, t.Status, strconv.Itoa(t.PartNo), strconv.FormatInt(t.Line, 10)}
}
func normalized(t *reconcile.Trade) *reconcile.Trade {
	if t == nil {
		return nil
	}
	r := *t
	r.Line = 0
	r.PartNo = 0
	return &r
}

// Create isolates writes under a random sibling. A lost lease, failed stage
// or failed invariant leaves the committed attempt name unavailable.
func Create(ctx context.Context, dir string, m Meta, o reconcile.Options, stage func([]reconcile.Difference) error) (Result, error) {
	var res Result
	if m.AttemptID == "" || m.SnapshotID == "" || m.Build == "" || m.RuleVersion == "" || m.Revision < 1 || m.DigestA == "" || m.DigestB == "" {
		return res, invalid()
	}
	final, e := filepath.Abs(dir)
	if e != nil {
		return res, e
	}
	parent := filepath.Dir(final)
	if e = ensureDir(parent); e != nil {
		return res, e
	}
	if _, err := os.Lstat(final); !errors.Is(err, os.ErrNotExist) {
		return res, os.ErrExist
	}
	tmp, e := os.MkdirTemp(parent, ".sealing-")
	if e != nil {
		return res, e
	}
	defer func() {
		if tmp != "" {
			_ = os.Chmod(tmp, 0700)
			_ = os.RemoveAll(tmp)
		}
	}()
	df, e := start(tmp, differences)
	if e != nil {
		return res, e
	}
	defer df.f.Close()
	cf, e := start(tmp, controls)
	if e != nil {
		return res, e
	}
	defer cf.f.Close()
	dc, cc := csv.NewWriter(df.bw), csv.NewWriter(cf.bw)
	header := []string{"key", "kind", "reasons", "delta_minor"}
	for _, side := range []string{"a", "b"} {
		for _, col := range []string{"security_id", "side", "quantity", "amount_minor", "currency", "status", "part_no", "line"} {
			header = append(header, side+"_"+col)
		}
	}
	if e = dc.Write(header); e != nil {
		return res, e
	}
	if e = cc.Write([]string{"kind", "key", "unit", "a", "b", "diff_a", "diff_b", "delta"}); e != nil {
		return res, e
	}
	h := sha256.New()
	semantic := json.NewEncoder(h)
	if e = semantic.Encode([]string{m.ScopeID, m.BusinessDate, m.RuleVersion}); e != nil {
		return res, e
	}
	var nd, nc int64
	const segment = 1000
	batch := make([]reconcile.Difference, 0, segment)
	flush := func() error {
		if len(batch) == 0 {
			return nil
		}
		if err := stage(batch); err != nil {
			return err
		}
		clear(batch)
		batch = batch[:0]
		return nil
	}
	req := reconcile.Request{ScopeID: m.ScopeID, BusinessDate: m.BusinessDate, DirA: m.DirA, DirB: m.DirB, DigestA: m.DigestA, DigestB: m.DigestB}
	notify := o.Peak
	o.Peak = func(bytes int64) {
		res.SortPeakBytes = bytes
		if notify != nil {
			notify(bytes)
		}
	}
	res.Summary, e = reconcile.Run(ctx, req, o, reconcile.Sink{
		Difference: func(d reconcile.Difference) error {
			row := []string{d.Key, d.Kind, strings.Join(d.Reasons, "|"), d.DeltaMinor}
			row = append(row, fields(d.A)...)
			row = append(row, fields(d.B)...)
			if err := dc.Write(row); err != nil {
				return err
			}
			nd++
			normalizedDiff := d
			normalizedDiff.A = normalized(d.A)
			normalizedDiff.B = normalized(d.B)
			if err := semantic.Encode(normalizedDiff); err != nil {
				return err
			}
			if stage != nil {
				batch = append(batch, d)
				if len(batch) == segment {
					return flush()
				}
			}
			return nil
		},
		Control: func(c reconcile.Control) error {
			if err := cc.Write([]string{c.Kind, c.Key, c.Unit, c.A, c.B, c.DiffA, c.DiffB, c.Delta}); err != nil {
				return err
			}
			nc++
			if c.Kind == "AMOUNT" {
				res.Controls = append(res.Controls, c)
			}
			return semantic.Encode(c)
		},
	})
	if e != nil {
		return res, e
	}
	if !res.Summary.Conserved || nd != res.Summary.Different+res.Summary.OnlyA+res.Summary.OnlyB {
		return res, invalid()
	}
	if e = flush(); e != nil {
		return res, e
	}
	dc.Flush()
	cc.Flush()
	if e = dc.Error(); e != nil {
		return res, e
	}
	if e = cc.Error(); e != nil {
		return res, e
	}
	d, e := df.seal(nd)
	if e != nil {
		return res, e
	}
	c, e := cf.seal(nc)
	if e != nil {
		return res, e
	}
	if e = semantic.Encode(res.Summary); e != nil {
		return res, e
	}
	res.ContentDigest = hex.EncodeToString(h.Sum(nil))
	s, e := save(tmp, summary, res.Summary)
	if e != nil {
		return res, e
	}
	meta := manifest{Meta: m, GeneratedAt: time.Now().UTC().Format(time.RFC3339Nano), ContentDigest: res.ContentDigest, Summary: res.Summary, Files: []file{d, c, s}}
	seal, e := save(tmp, index, meta)
	if e != nil {
		return res, e
	}
	res.Digest = seal.SHA256
	if e = Verify(ctx, tmp, res.Digest); e != nil {
		return res, e
	}
	if e = os.Chmod(tmp, 0550); e != nil {
		return res, e
	}
	if e = syncDir(tmp); e != nil {
		return res, e
	}
	if e = ctx.Err(); e != nil {
		return res, e
	}
	if e = os.Rename(tmp, final); e != nil {
		return res, e
	}
	tmp = ""
	return res, syncDir(parent)
}
