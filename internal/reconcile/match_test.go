package reconcile

import (
	"context"
	"encoding/json"
	"fmt"
	"math/rand"
	"os"
	"reflect"
	"slices"
	"strings"
	"testing"

	"recon/tests/fixtures"
)

func row(n int) Trade {
	return Trade{Market: "MARKET", TradeID: fmt.Sprintf("T%05d", n), SubID: "01", SecurityID: "000001", Side: "BUY", Quantity: "10", AmountMinor: fmt.Sprint(123 + n), Currency: "CNY", Status: "FILLED"}
}
func run(t *testing.T, a, b string, o Options) (Summary, []Difference, []Control, error) {
	t.Helper()
	var d []Difference
	var c []Control
	if o.WorkDir == "" {
		o.WorkDir = t.TempDir()
	}
	s, e := Run(t.Context(), Request{ScopeID: scope, BusinessDate: day, DirA: a, DirB: b}, o, Sink{Difference: func(diff Difference) error { d = append(d, diff); return nil }, Control: func(total Control) error { c = append(c, total); return nil }})
	files, err := os.ReadDir(o.WorkDir)
	must(t, err)
	if len(files) > 0 {
		t.Fatal("work leak", files)
	}
	return s, d, c, e
}
func TestOffset(t *testing.T) {
	fixtures.LogInputs(t, "A10", map[string]map[string]string{"offset": fixtures.Pair(t, input+"A", input+"B")})
	s, d, c, e := run(t, input+"A", input+"B", Options{})
	must(t, e)
	b, e := json.Marshal(struct {
		Summary
		D []Difference `json:"differences"`
	}{s, d})
	must(t, e)
	var got, want map[string]any
	must(t, json.Unmarshal(b, &got))
	must(t, json.Unmarshal(read(t, "../../tests/golden/offset.json"), &want))
	for _, v := range got["differences"].([]any) {
		r := v.(map[string]any)
		delete(r, "a")
		delete(r, "b")
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%v != %v", got, want)
	}
	if len(c) != 2 || c[0].Delta != "0" || c[1].Delta != "0" || d[0].A.SecurityID != "000001" || d[0].A.SubID != "01" || d[0].A.Line != 2 {
		t.Fatalf("bad detail %#v %#v", d, c)
	}
	t.Logf("OBSERVED A10 %s", b)
}
func TestSort(t *testing.T) {
	var a, b []Trade
	for i := 0; i < 127; i++ {
		a = append(a, row(i))
		b = append(b, row(126-i))
	}
	b[2].AmountMinor = "90"
	b[110].AmountMinor = "50"
	da, db := fixture(t, "A", a[:7], a[7:]), fixture(t, "B", b[:17], b[17:])
	s, d, _, e := run(t, da, db, Options{ChunkBytes: 1, FanIn: 2})
	must(t, e)
	if !s.Conserved || s.Matched != 125 || s.Different != 2 || len(d) != 2 || d[0].Key >= d[1].Key || d[0].A.PartNo != 2 {
		t.Fatal(s, d)
	}
	b = append(b, row(126))
	_, _, _, e = run(t, da, fixture(t, "B", b[:3], b[3:]), Options{ChunkBytes: 1, FanIn: 2})
	if Code(e) != "DUPLICATE_KEY" {
		t.Fatal(e)
	}
	_, _, _, e = run(t, da, db, Options{DiskBytes: 1, ChunkBytes: 1})
	if Code(e) != "RESOURCE_LIMIT" {
		t.Fatal(e)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	_, e = Run(ctx, Request{ScopeID: scope, BusinessDate: day, DirA: da, DirB: db}, Options{}, Sink{})
	if Code(e) != "CANCELLED" {
		t.Fatal(e)
	}
	if _, e = Validate(t.Context(), da, scope, day, "A", 1); e != nil {
		t.Fatal(e)
	}
}
func TestMatch(t *testing.T) {
	const base = "../../tests/fixtures/multicurrency/"
	fixtures.LogInputs(t, "A11", map[string]map[string]string{"multicurrency": fixtures.Pair(t, base+"A", base+"B")})
	s, d, c, e := run(t, base+"A", base+"B", Options{})
	must(t, e)
	if !s.Conserved || s.OnlyA != 1 || s.OnlyB != 1 || s.Different != 2 || len(d) != 4 || len(c) != 4 || s.TotalAMinor != "" || d[0].DeltaMinor != "" || d[1].B != nil || d[3].A != nil || strings.Join(d[2].Reasons, ",") != "QUANTITY,SECURITY_ID,SIDE" {
		t.Fatal(s, d, c)
	}
	expected := map[string][3]string{"CNY": {"375", "253", "122"}, "USD": {"0", "1", "-1"}, "000001": {"30", "20", "10"}, "000002": {"0", "12", "-12"}}
	for _, r := range c {
		want, ok := expected[r.Key]
		if !ok || want != [3]string{r.A, r.B, r.Delta} {
			t.Fatal("control", r, want)
		}
		delete(expected, r.Key)
	}
	if len(expected) != 0 {
		t.Fatal("missing totals", expected)
	}
	details, e := json.Marshal(map[string]any{"summary": s, "controls": c})
	must(t, e)
	t.Logf("OBSERVED A11 %s", details)

}
func TestMatchZero(t *testing.T) {
	a := fixture(t, "A", nil)
	b := fixture(t, "B", nil)
	s, d, c, e := run(t, a, b, Options{})
	must(t, e)
	if s.Result != "MATCHED" || len(d) > 0 || len(c) != 1 || !s.Conserved {
		t.Fatal(s)
	}
	s, d, _, e = run(t, a, input+"B", Options{})
	must(t, e)
	if s.OnlyB != 2 || len(d) != 2 || d[0].Kind != "R" || d[0].A != nil || d[0].B == nil {
		t.Fatal(s, d)
	}
}
func TestReference(t *testing.T) {
	rng := rand.New(rand.NewSource(71))
	var a, b []Trade
	for i := 0; i < 1000; i++ {
		a = append(a, row(rng.Intn(15000)))
		b = append(b, row(rng.Intn(15000)))
		if i%12 == 0 {
			b = append(b, a[i])
		}
		if i%16 == 0 {
			v := a[i]
			v.Status = "PARTIAL"
			b = append(b, v)
		}
	}
	clean := func(x []Trade) ([]Trade, map[string]Trade) {
		y := []Trade{}
		m := map[string]Trade{}
		for _, r := range x {
			if _, ok := m[r.TradeID]; ok {
				continue
			}
			m[r.TradeID] = r
			y = append(y, r)
		}
		return y, m
	}
	a, ma := clean(a)
	b, mb := clean(b)
	var want []string
	for k, r := range ma {
		v, ok := mb[k]
		if !ok {
			want = append(want, k+"L")
		} else if r != v {
			want = append(want, k+"D")
		}
	}
	for k := range mb {
		if _, ok := ma[k]; !ok {
			want = append(want, k+"R")
		}
	}
	slices.Sort(want)
	_, diff, _, e := run(t, fixture(t, "A", a), fixture(t, "B", b), Options{ChunkBytes: 4096, FanIn: 3})
	must(t, e)
	var got []string
	for _, d := range diff {
		r := d.A
		if r == nil {
			r = d.B
		}
		got = append(got, r.TradeID+d.Kind)
	}
	if !slices.Equal(got, want) {
		t.Fatalf("diff mismatch got %d want %d", len(got), len(want))
	}
}
