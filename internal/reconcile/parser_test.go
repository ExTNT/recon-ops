package reconcile

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const input = "../../tests/fixtures/offset/"
const scope = "TEST01"
const day = "2026-12-18"

func must(t testing.TB, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}
func read(t testing.TB, path string) []byte {
	t.Helper()
	b, e := os.ReadFile(path)
	must(t, e)
	return b
}
func save(t testing.TB, path string, b []byte) { t.Helper(); must(t, os.WriteFile(path, b, 0600)) }
func fixtureHash(b []byte) string              { d := sha256.Sum256(b); return hex.EncodeToString(d[:]) }
func TestContract(t *testing.T) {
	for side, want := range map[string]string{"A": "4ebf87316915980107a9b6a23080c4f27a4f90951d2efc3c09183753d280f95e", "B": "6ad2fd19ef2e9cfa0e83524f98f69505ee1cbae0531dc8e979856cc708f314d1"} {
		var built bytes.Buffer
		fmt.Fprintln(&built, Header)
		amounts := [2]int{10000, 20000}
		if side == "B" {
			amounts = [2]int{11000, 19000}
		}
		for i, amount := range amounts {
			fmt.Fprintf(&built, "%s,%s,XTEST,T%03d,01,000001,BUY,100,%d,CNY,FILLED\n", scope, day, i+1, amount)
		}
		b := read(t, input+side+"/trades-001.csv")
		if !bytes.Equal(b, built.Bytes()) || built.Len() != 229 || fixtureHash(built.Bytes()) != want {
			t.Fatal(side, "fixture changed")
		}
		m, err := Validate(context.Background(), input+side, scope, day, side, 1)
		must(t, err)
		if len(m.Parts) != 1 || m.Parts[0].SHA256 != want {
			t.Fatal(m)
		}
	}
}
func TestContractManifest(t *testing.T) {
	b := string(read(t, input+"A/manifest.json"))
	for name, change := range map[string][2]string{
		"schema":     {"v1", "v2"},
		"unexpected": {"{", "{\"x\":0,"},
		"duplicates": {"{", "{\"source\":\"A\","},
		"case":       {"scope_id", "Scope_id"},
		"null":       {"false", "null"},
		"calendar":   {"2026-12-18", "2026-02-30"},
		"correction": {"\"source_version\": 1", "\"source_version\": 2"},
		"traversal":  {"trades-001.csv", "../trades-001.csv"},
		"part":       {"\"part_no\": 1", "\"part_no\": 2"},
		"required":   {"\"zero_declared\": false,", ""},
		"nested":     {"\"bytes\":", "\"what\":1,\"bytes\":"},
		"amount":     {"30000", "300.00"},
		"date_time":  {"17:00:00", "25:00:00"},
	} {
		t.Run(name, func(t *testing.T) {
			d := t.TempDir()
			save(t, d+"/manifest.json", []byte(strings.Replace(b, change[0], change[1], 1)))
			if _, err := ReadManifest(d); Code(err) != "INVALID_MANIFEST" {
				t.Fatalf("accepted or wrong error %v", err)
			}
		})
	}
}
func TestParser(t *testing.T) {
	for name, change := range map[string][2]string{
		"bad_header": {"currency,", ""},
		"short":      {"XTEST,", ""},
		"long":       {"XTEST", "XTEST,1"},
		"line":       {"XTEST", strings.Repeat("a", 1<<16)},
		"bom":        {"scope_id", "\ufeffscope_id"},
		"crlf":       {"\n", "\r\n"},
		"date":       {"2026-12-18", "2026-12-19"},
		"precision":  {"10000", "100.00"},
		"negative":   {"10000", "-1"},
		"overflow":   {"10000", strings.Repeat("9", 39)},
		"zero_qty":   {",100,", ",0,"},
		"coding":     {"000001", "\xff"},
		"reversal":   {"FILLED", "REVERSED"},
		"formula":    {"T001", "=CMD"},
	} {
		t.Run(name, func(t *testing.T) {
			d := t.TempDir()
			m, err := ReadManifest(input + "A")
			must(t, err)
			raw := []byte(strings.Replace(string(read(t, input+"A/trades-001.csv")), change[0], change[1], 1))
			save(t, d+"/trades-001.csv", raw)
			m.Parts[0].Bytes = int64(len(raw))
			m.Parts[0].SHA256 = fixtureHash(raw)
			b, e := json.Marshal(m)
			must(t, e)
			save(t, d+"/manifest.json", b)
			_, err = Validate(t.Context(), d, scope, day, "A", 1)
			var ae *Error
			if !errors.As(err, &ae) || ae.PartNo != 1 || ae.Line < 1 || ae.Code != "INVALID_RECORD" {
				t.Fatalf("rejection %v", err)
			}
		})
	}
}
func TestParserSymlink(t *testing.T) {
	d := t.TempDir()
	abs, e := filepath.Abs(input + "A")
	must(t, e)
	save(t, d+"/manifest.json", read(t, input+"A/manifest.json"))
	_, e = Validate(t.Context(), d, scope, day, "A", 1)
	if Code(e) != "MISSING_PART" {
		t.Fatal(e)
	}
	must(t, os.Symlink(abs+"/trades-001.csv", d+"/trades-001.csv"))
	if _, e = Validate(t.Context(), d, scope, day, "A", 1); e == nil {
		t.Fatal("followed symlink")
	}
	must(t, os.Symlink(abs, d+"/linked"))
	if _, e = ReadManifest(d + "/linked"); e == nil {
		t.Fatal("followed directory symlink")
	}
}
func fixture(t *testing.T, side string, parts ...[]Trade) string {
	t.Helper()
	m, err := ReadManifest(input + side)
	must(t, err)
	d := t.TempDir()
	m.Parts = nil
	m.Totals = nil
	m.PartCount = len(parts)
	amounts := map[string]int{}
	counts := map[string]int64{}
	for i, part := range parts {
		name := fmt.Sprintf("trades-%03d.csv", i+1)
		s := Header + "\n"
		for _, r := range part {
			s += strings.Join([]string{scope, day, r.Market, r.TradeID, r.SubID, r.SecurityID, r.Side, r.Quantity, r.AmountMinor, r.Currency, r.Status},
				",") + "\n"
			var n int
			_, err := fmt.Sscan(r.AmountMinor, &n)
			must(t, err)
			amounts[r.Currency] += n
			counts[r.Currency]++
		}
		save(t, d+"/"+name, []byte(s))
		m.Parts = append(m.Parts, Part{PartNo: i + 1, Name: name, Bytes: int64(len(s)), Records: int64(len(part)), SHA256: fixtureHash([]byte(s))})
	}
	m.ZeroDeclared = len(amounts) == 0
	if m.ZeroDeclared {
		amounts["CNY"] = 0
	}
	for currency, n := range amounts {
		m.Totals = append(m.Totals, Total{Currency: currency, AmountMinor: fmt.Sprint(n), Records: counts[currency]})
	}
	b, e := json.Marshal(m)
	must(t, e)
	save(t, d+"/manifest.json", b)
	return d
}
