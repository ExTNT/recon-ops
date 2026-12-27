package reconcile

import (
	"io"
	"recon/internal/domain"
	"slices"
	"strings"
)

type Control struct {
	Kind  string `json:"kind"`
	Key   string `json:"key"`
	Unit  string `json:"unit"`
	A     string `json:"a"`
	B     string `json:"b"`
	DiffA string `json:"diff_a"`
	DiffB string `json:"diff_b"`
	Delta string `json:"delta"`
}

// ValidAmountControls checks the wire form before PostgreSQL numeric
// conversion, which otherwise accepts exponents and rounds fractions.
// Seal independently checks arithmetic against the original manifests.
func ValidAmountControls(rows []Control) bool {
	var prev string
	for _, c := range rows {
		if c.Kind != "AMOUNT" || c.Unit != "MINOR" || !validCurrency(c.Key) || c.Key <= prev ||
			!domain.Valid(c.A) || !domain.Valid(c.B) || !domain.Valid(c.DiffA) || !domain.Valid(c.DiffB) ||
			c.Delta == "-0" || !domain.Valid(strings.TrimPrefix(c.Delta, "-")) {
			return false
		}
		prev = c.Key
	}
	return len(rows) > 0
}

type columns [4]domain.Amount

func (c columns) verify(kind, key, unit string, sink Sink) error {
	delta := c[0].Sub(c[1]).String()
	if delta != c[2].Sub(c[3]).String() {
		return &Error{Code: "INVARIANT_FAILED"}
	}
	if sink.Control != nil {
		return sink.Control(Control{Kind: kind, Key: key, Unit: unit, A: c[0].String(), B: c[1].String(), DiffA: c[2].String(), DiffB: c[3].String(), Delta: delta})
	}
	return nil
}

type controls struct {
	funds [4]ledger
	// Security cardinality may approach total record count. Cache a bounded
	// number and spill partial totals into an independent external sorter.
	securities map[string]columns
	quantities sorter
}

func newControls(w *workspace) *controls {
	v := &controls{securities: make(map[string]columns), quantities: sorter{w: w}}
	for i := range v.funds {
		v.funds[i] = make(ledger)
	}
	return v
}
func (v *controls) quantity(index int, t Trade) error {
	n, e := domain.Parse(t.Quantity)
	if e != nil {
		return e
	}
	c := v.securities[t.SecurityID]
	c[index], e = c[index].Add(n)
	if e != nil {
		return e
	}
	v.securities[t.SecurityID] = c
	if len(v.securities) >= 8192 || int64(len(v.securities))*512 >= v.quantities.w.ChunkBytes {
		return v.spill()
	}
	return nil
}
func (v *controls) spill() error {
	for k, c := range v.securities {
		line := strings.Join([]string{k, c[0].String(), c[1].String(), c[2].String(), c[3].String()}, "\t")
		if err := v.quantities.add(line); err != nil {
			return err
		}
	}
	clear(v.securities)
	return nil
}
func (v *controls) output(d Difference) error {
	for i, t := range [2]*Trade{d.A, d.B} {
		if t == nil {
			continue
		}
		if err := v.funds[i+2].add(t.Currency, t.AmountMinor); err != nil {
			return err
		}
		if err := v.quantity(i+2, *t); err != nil {
			return err
		}
	}
	return nil
}
func (v *controls) verify(s *Summary, sink Sink) error {
	if !s.validCounts() {
		return &Error{Code: "INVARIANT_FAILED"}
	}
	var keys []string
	seen := map[string]bool{}
	for _, f := range v.funds {
		for k := range f {
			if !seen[k] {
				seen[k] = true
				keys = append(keys, k)
			}
		}
	}
	slices.Sort(keys)
	for _, k := range keys {
		var c columns
		for i := range c {
			c[i] = v.funds[i][k].amount
		}
		if err := c.verify("AMOUNT", k, "MINOR", sink); err != nil {
			return err
		}
		if len(keys) == 1 {
			s.TotalAMinor = c[0].String()
			s.TotalBMinor = c[1].String()
		}
	}
	if err := v.spill(); err != nil {
		return err
	}
	r, e := v.quantities.finish()
	if e != nil {
		return e
	}
	defer r.close()
	var key string
	var totals columns
	for {
		if err := v.quantities.w.ctx.Err(); err != nil {
			return err
		}
		if err := r.advance(); err == io.EOF {
			break
		} else if err != nil {
			return err
		}
		fields := strings.Split(r.value, "\t")
		if len(fields) != 5 {
			return &Error{Code: "INVARIANT_FAILED"}
		}
		if key != "" && key != fields[0] {
			if err := totals.verify("QUANTITY", key, "UNIT", sink); err != nil {
				return err
			}
			totals = columns{}
		}
		key = fields[0]
		for i := range totals {
			n, e := domain.Parse(fields[i+1])
			if e != nil {
				return e
			}
			totals[i], e = totals[i].Add(n)
			if e != nil {
				return e
			}
		}
	}
	if key != "" {
		return totals.verify("QUANTITY", key, "UNIT", sink)
	}
	return nil
}
