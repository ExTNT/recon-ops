// Package reconcile verifies the immutable wire format and performs bounded
// external sort and merge reconciliation. It has no database dependencies.
package reconcile

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strings"
	"syscall"
	"time"
	"unicode/utf8"

	"recon/internal/domain"
)

const (
	SchemaVersion = "trade-csv/v1"
	MaxManifest   = 1 << 20
	MaxParts      = 1000
	MaxPartBytes  = 8 << 30
	MaxRecords    = 100_000_000
)

type Manifest struct {
	SchemaVersion   string  `json:"schema_version"`
	ScopeID         string  `json:"scope_id"`
	BusinessDate    string  `json:"business_date"`
	Source          string  `json:"source"`
	SourceVersion   int     `json:"source_version"`
	CorrectsVersion int     `json:"corrects_version,omitempty"`
	FileType        string  `json:"file_type"`
	GeneratedAt     string  `json:"generated_at"`
	ZeroDeclared    bool    `json:"zero_declared"`
	PartCount       int     `json:"part_count"`
	Parts           []Part  `json:"parts"`
	Totals          []Total `json:"totals"`
}
type Part struct {
	PartNo  int    `json:"part_no"`
	Name    string `json:"name"`
	Bytes   int64  `json:"bytes"`
	Records int64  `json:"records"`
	SHA256  string `json:"sha256"`
}
type Total struct {
	Currency    string `json:"currency"`
	AmountMinor string `json:"amount_minor"`
	Records     int64  `json:"records"`
}
type Error struct {
	Code   string `json:"code"`
	Source string `json:"source,omitempty"`
	PartNo int    `json:"part_no,omitempty"`
	Line   int64  `json:"line,omitempty"`
}

func (e *Error) Error() string {
	return fmt.Sprintf("%s source=%s part=%d line=%d", e.Code, e.Source, e.PartNo, e.Line)
}
func Code(err error) string {
	if err == nil {
		return ""
	}
	var e *Error
	if errors.As(err, &e) {
		return e.Code
	}
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return "CANCELLED"
	}
	if errors.Is(err, domain.ErrPrecision) {
		return "PRECISION_OVERFLOW"
	}
	return "STORAGE_ERROR"
}

// Open every path component without following symlinks. A FIFO must not
// block a scanner even if a producer replaces a directory entry between calls.
func OpenFile(path string) (*os.File, error) {
	p, err := filepath.Abs(path)
	if err != nil {
		return nil, err
	}
	const flags = syscall.O_RDONLY | syscall.O_CLOEXEC | syscall.O_NOFOLLOW | syscall.O_NONBLOCK
	fd, err := syscall.Open("/", flags|syscall.O_DIRECTORY, 0)
	if err != nil {
		return nil, err
	}
	seg := strings.Split(strings.TrimPrefix(p, "/"), "/")
	for i, s := range seg {
		mask := flags
		if i < len(seg)-1 {
			mask |= syscall.O_DIRECTORY
		}
		next, e := syscall.Openat(fd, s, mask, 0)
		syscall.Close(fd)
		if e != nil {
			if errors.Is(e, syscall.ELOOP) || errors.Is(e, syscall.ENOTDIR) {
				return nil, &Error{Code: "UNSAFE_PATH"}
			}
			return nil, e
		}
		fd = next
	}
	file := os.NewFile(uintptr(fd), p)
	info, e := file.Stat()
	if e != nil || !info.Mode().IsRegular() {
		file.Close()
		return nil, &Error{Code: "UNSAFE_PATH"}
	}
	return file, nil
}
func Digest(path string) (string, error) {
	f, err := OpenFile(path)
	if err != nil {
		return "", err
	}
	defer f.Close()
	h := sha256.New()
	if _, err = io.Copy(h, f); err != nil {
		return "", err
	}
	return hex.EncodeToString(h.Sum(nil)), nil
}

// encoding/json alone accepts repeated fields, null for scalar values and
// case-insensitive names. Traverse the typed shape first to reject ambiguity.
func shape(d *json.Decoder, t reflect.Type) bool {
	tok, e := d.Token()
	if e != nil || tok == nil {
		return false
	}
	switch t.Kind() {
	case reflect.Struct:
		if tok != json.Delim('{') {
			return false
		}
		required := map[string]bool{}
		types := map[string]reflect.Type{}
		for i := 0; i < t.NumField(); i++ {
			f := t.Field(i)
			name, opt, _ := strings.Cut(f.Tag.Get("json"), ",")
			types[name] = f.Type
			if opt != "omitempty" {
				required[name] = true
			}
		}
		for d.More() {
			k, e := d.Token()
			name, ok := k.(string)
			if e != nil || !ok || types[name] == nil || !shape(d, types[name]) {
				return false
			}
			delete(types, name)
			delete(required, name)
		}
		end, e := d.Token()
		return len(required) == 0 && e == nil && end == json.Delim('}')
	case reflect.Slice:
		if tok != json.Delim('[') {
			return false
		}
		for d.More() {
			if !shape(d, t.Elem()) {
				return false
			}
		}
		end, e := d.Token()
		return e == nil && end == json.Delim(']')
	case reflect.String:
		_, ok := tok.(string)
		return ok
	case reflect.Bool:
		_, ok := tok.(bool)
		return ok
	default:
		_, ok := tok.(json.Number)
		return ok
	}
}

var (
	nameRE      = regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9._-]{0,119}[.]csv$")
	shaRE       = regexp.MustCompile("^[0-9a-f]{64}$")
	generatedRE = regexp.MustCompile("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,9})?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$")
)

func validCurrency(s string) bool {
	return len(s) == 3 && s[0] >= 'A' && s[0] <= 'Z' && s[1] >= 'A' && s[1] <= 'Z' && s[2] >= 'A' && s[2] <= 'Z'
}
func (m Manifest) valid() bool {
	if m.SchemaVersion != SchemaVersion || !validID(m.ScopeID) || m.FileType != "trades" || (m.Source != "A" && m.Source != "B") || m.SourceVersion < 1 || m.SourceVersion > 2147483647 || m.CorrectsVersion < 0 || m.CorrectsVersion >= m.SourceVersion || (m.SourceVersion > 1 && m.CorrectsVersion == 0) {
		return false
	}
	if _, e := time.Parse(time.DateOnly, m.BusinessDate); e != nil || strings.HasPrefix(m.BusinessDate, "0000-") {
		return false
	}
	if _, e := time.Parse(time.RFC3339, m.GeneratedAt); e != nil || !generatedRE.MatchString(m.GeneratedAt) {
		return false
	}
	if m.PartCount < 1 || m.PartCount > MaxParts || m.PartCount != len(m.Parts) || len(m.Totals) == 0 {
		return false
	}
	names := map[string]bool{}
	var count int64
	for i, p := range m.Parts {
		if p.PartNo != i+1 || !nameRE.MatchString(p.Name) || names[p.Name] || p.Bytes < 1 || p.Bytes > MaxPartBytes || p.Records < 0 || p.Records > MaxRecords || !shaRE.MatchString(p.SHA256) {
			return false
		}
		names[p.Name] = true
		count += p.Records
	}
	if count > MaxRecords || m.ZeroDeclared != (count == 0) {
		return false
	}
	currencies := map[string]bool{}
	for _, t := range m.Totals {
		if !validCurrency(t.Currency) || currencies[t.Currency] || !domain.Valid(t.AmountMinor) || t.Records < 0 || t.Records > MaxRecords || m.ZeroDeclared != (t.Records == 0) || (m.ZeroDeclared && t.AmountMinor != "0") {
			return false
		}
		currencies[t.Currency] = true
		count -= t.Records
	}
	return count == 0
}
func ReadManifest(dir string) (Manifest, error) { return readManifest(dir, "") }
func readManifest(dir, digest string) (Manifest, error) {
	var m Manifest
	f, err := OpenFile(filepath.Join(dir, "manifest.json"))
	if errors.Is(err, os.ErrNotExist) {
		return m, &Error{Code: "MISSING_MANIFEST"}
	}
	if err != nil {
		return m, err
	}
	defer f.Close()
	data, e := io.ReadAll(io.LimitReader(f, MaxManifest+1))
	if e != nil {
		return m, e
	}
	if digest != "" {
		hash := sha256.Sum256(data)
		if hex.EncodeToString(hash[:]) != digest {
			return m, &Error{Code: "BAD_DIGEST"}
		}
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	if len(data) > MaxManifest || !utf8.Valid(data) || !shape(dec, reflect.TypeOf(m)) || json.Unmarshal(data, &m) != nil || !m.valid() {
		return Manifest{}, &Error{Code: "INVALID_MANIFEST"}
	}
	return m, nil
}
