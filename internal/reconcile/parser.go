package reconcile

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"

	"recon/internal/domain"
)

const (
	Header    = "scope_id,business_date,market,trade_id,sub_id,security_id,side,quantity,amount_minor,currency,status"
	MaxRecord = 2048
)

type Trade struct {
	Market      string `json:"market"`
	TradeID     string `json:"trade_id"`
	SubID       string `json:"sub_id"`
	SecurityID  string `json:"security_id"`
	Side        string `json:"side"`
	Quantity    string `json:"quantity"`
	AmountMinor string `json:"amount_minor"`
	Currency    string `json:"currency"`
	Status      string `json:"status"`
	PartNo      int    `json:"part_no"`
	Line        int64  `json:"line"`
}

func validID(s string) bool {
	if len(s) < 1 || len(s) > 64 {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || c >= '0' && c <= '9' || (i > 0 && (c == '_' || c == '.' || c == '-')) {
			continue
		}
		return false
	}
	return true
}

// v1 fields are deliberately unquoted. Every allowed value is ASCII and no
// field can contain a delimiter or line break. Bound rows before allocation.
func parseRow(data string, m *Manifest, part int, line int64) (Trade, bool) {
	f := strings.SplitN(data, ",", 12)
	if len(f) != 11 || f[0] != m.ScopeID || f[1] != m.BusinessDate {
		return Trade{}, false
	}
	t := Trade{Market: f[2], TradeID: f[3], SubID: f[4], SecurityID: f[5], Side: f[6], Quantity: f[7], AmountMinor: f[8], Currency: f[9], Status: f[10], PartNo: part, Line: line}
	valid := validID(t.Market) && validID(t.TradeID) && validID(t.SubID) && validID(t.SecurityID) && (t.Side == "BUY" || t.Side == "SELL") && domain.Valid(t.Quantity) && t.Quantity != "0" && domain.Valid(t.AmountMinor) && validCurrency(t.Currency) && (t.Status == "FILLED" || t.Status == "PARTIAL" || t.Status == "PARTIALLY_FILLED")
	return t, valid
}

type amountCount struct {
	amount domain.Amount
	count  int64
}
type ledger map[string]amountCount

func (s ledger) add(currency, value string) error {
	a, e := domain.Parse(value)
	if e != nil {
		return e
	}
	c := s[currency]
	c.amount, e = c.amount.Add(a)
	if e != nil {
		return e
	}
	c.count++
	s[currency] = c
	return nil
}
func (s ledger) agrees(m Manifest) bool {
	if len(s) != len(m.Totals) {
		return false
	}
	for _, want := range m.Totals {
		actual, ok := s[want.Currency]
		if !ok || want.Records != actual.count || want.AmountMinor != actual.amount.String() {
			return false
		}
	}
	return true
}

func Validate(ctx context.Context, dir, scope, date, source string, version int) (Manifest, error) {
	m, _, e := consume(ctx, dir, scope, date, source, version, "", nil)
	return m, e
}
func consume(ctx context.Context, dir, scope, date, source string, version int, digest string, emit func(Trade) error) (Manifest, ledger, error) {
	m, e := readManifest(dir, digest)
	if e != nil {
		return m, nil, e
	}
	if m.ScopeID != scope || m.BusinessDate != date || m.Source != source || (version != 0 && m.SourceVersion != version) {
		return m, nil, &Error{Source: source, Code: "IDENTITY_MISMATCH"}
	}
	sums := make(ledger)
	if m.ZeroDeclared {
		for _, t := range m.Totals {
			sums[t.Currency] = amountCount{}
		}
	}
	for _, part := range m.Parts {
		if err := ctx.Err(); err != nil {
			return m, nil, err
		}
		if err := consumePart(ctx, dir, &m, part, sums, emit); err != nil {
			return m, nil, err
		}
	}
	if !sums.agrees(m) {
		return m, nil, &Error{Code: "CONTROL_MISMATCH", Source: source}
	}
	return m, sums, nil
}
func consumePart(ctx context.Context, dir string, m *Manifest, p Part, sums ledger, emit func(Trade) error) error {
	var line int64
	reject := func(code string) error { return &Error{Source: m.Source, Code: code, PartNo: p.PartNo, Line: line} }
	f, e := OpenFile(filepath.Join(dir, p.Name))
	if errors.Is(e, os.ErrNotExist) {
		return reject("MISSING_PART")
	}
	if e != nil {
		return reject(Code(e))
	}
	defer f.Close()
	info, e := f.Stat()
	if e != nil {
		return e
	}
	if info.Size() != p.Bytes {
		return reject("BAD_LENGTH")
	}
	h := sha256.New()
	r := bufio.NewReaderSize(io.TeeReader(io.LimitReader(f, p.Bytes+1), h), MaxRecord)
	var length int64
	for {
		if err := ctx.Err(); err != nil {
			return err
		}
		raw, e := r.ReadSlice('\n')
		if e == io.EOF && len(raw) == 0 {
			break
		}
		line++
		if e == io.EOF || e == bufio.ErrBufferFull {
			return reject("INVALID_RECORD")
		}
		if e != nil {
			return e
		}
		length += int64(len(raw))
		if line == 1 {
			if string(raw) != Header+"\n" {
				return reject("INVALID_RECORD")
			}
			continue
		}
		row, ok := parseRow(string(raw[:len(raw)-1]), m, p.PartNo, line)
		if !ok {
			return reject("INVALID_RECORD")
		}
		if line-1 > p.Records {
			return reject("CONTROL_MISMATCH")
		}
		if err := sums.add(row.Currency, row.AmountMinor); err != nil {
			return reject(Code(err))
		}
		if emit != nil {
			if err := emit(row); err != nil {
				return err
			}
		}
	}
	if line < 1 || length != p.Bytes {
		return reject("BAD_LENGTH")
	}
	if hex.EncodeToString(h.Sum(nil)) != p.SHA256 {
		return reject("BAD_DIGEST")
	}
	if line-1 != p.Records {
		return reject("CONTROL_MISMATCH")
	}
	return nil
}
