package reconcile

import (
	"encoding/json"
	"os"
	"recon/internal/domain"
	"strings"
	"testing"
)

func TestInvariantInjection(t *testing.T) {
	// Each side has a matched and a distinct trade. An independent perturbation
	// to any source, output counter or signed contribution must fail closed.
	original := Summary{CountA: 4, CountB: 4, Matched: 2, Different: 1, OnlyA: 1, OnlyB: 1}
	for i := 0; i < 6; i++ {
		s := original
		counter := []*int64{&s.CountA, &s.CountB, &s.Matched, &s.Different, &s.OnlyA, &s.OnlyB}
		*counter[i]++
		w, e := newWork(t.Context(), Options{WorkDir: t.TempDir()})
		must(t, e)
		if Code(newControls(w).verify(&s, Sink{})) != "INVARIANT_FAILED" {
			t.Fatalf("count %d", i)
		}
	}
	for _, kind := range []string{"AMOUNT", "QUANTITY"} {
		for i := 0; i < 4; i++ {
			w, e := newWork(t.Context(), Options{WorkDir: t.TempDir()})
			must(t, e)
			v := newControls(w)
			var c columns
			for j, raw := range []string{"20", "24", "10", "14"} {
				if i == j {
					raw = "9"
				}
				n, e := domain.Parse(raw)
				must(t, e)
				if kind == "AMOUNT" {
					v.funds[j]["CNY"] = amountCount{amount: n}
				} else {
					c[j] = n
				}
			}
			if kind == "QUANTITY" {
				v.securities["000001"] = c
			}
			s := original
			if Code(v.verify(&s, Sink{})) != "INVARIANT_FAILED" {
				t.Fatal(kind, i)
			}
		}
	}
}
func TestParserManifestMismatch(t *testing.T) {
	for _, field := range []string{"records", "sum", "bytes", "digest", "zero"} {
		dir := fixture(t, "A", []Trade{row(1)})
		m, e := ReadManifest(dir)
		must(t, e)
		switch field {
		case "records":
			m.Parts[0].Records++
			m.Totals[0].Records++
		case "sum":
			m.Totals[0].AmountMinor = "2"
		case "bytes":
			m.Parts[0].Bytes++
		case "digest":
			m.Parts[0].SHA256 = strings.Repeat("0", 64)
		case "zero":
			m.ZeroDeclared = true
		}
		raw, e := json.Marshal(m)
		must(t, e)
		save(t, dir+"/manifest.json", raw)
		if _, e = Validate(t.Context(), dir, scope, day, "A", 1); e == nil {
			t.Fatal(field)
		}
	}
}
func TestParserOverflow(t *testing.T) {
	a := make(ledger)
	must(t, a.add("CNY", strings.Repeat("9", 38)))
	if e := a.add("CNY", "1"); e != domain.ErrPrecision {
		t.Fatal(e)
	}
	b := newControls(&workspace{Options: Options{ChunkBytes: 4096}})
	tr := row(1)
	tr.Quantity = strings.Repeat("9", 38)
	must(t, b.quantity(0, tr))
	tr.Quantity = "1"
	if e := b.quantity(0, tr); e != domain.ErrPrecision {
		t.Fatal(e)
	}
}
func TestSortScratchIntegrity(t *testing.T) {
	w, e := newWork(t.Context(), Options{WorkDir: t.TempDir()})
	must(t, e)
	f, e := w.writeRun(func(emit func(string) error) error { return emit("ABC") })
	must(t, e)
	must(t, os.WriteFile(f.path, []byte("DEF\n"), 0600))
	r, e := openRun(f)
	must(t, e)
	defer r.close()
	must(t, r.advance())
	if Code(r.advance()) != "INVARIANT_FAILED" {
		t.Fatal("scratch corruption")
	}
}
