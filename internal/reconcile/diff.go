package reconcile

import (
	"recon/internal/domain"
	"strings"
)

type Difference struct {
	Key        string   `json:"key"`
	Kind       string   `json:"kind"`
	Reasons    []string `json:"reasons"`
	A          *Trade   `json:"a"`
	B          *Trade   `json:"b"`
	DeltaMinor string   `json:"delta_minor,omitempty"`
}

func compare(prefix string, a, b *Trade) Difference {
	d := Difference{A: a, B: b}
	row := a
	if row == nil {
		row = b
	}
	d.Key = prefix + strings.ReplaceAll(row.rowKey(), "\t", "/")
	if a == nil {
		d.Kind = "R"
		d.Reasons = []string{"ONLY_B"}
		return d
	}
	if b == nil {
		d.Kind = "L"
		d.Reasons = []string{"ONLY_A"}
		return d
	}
	if a.AmountMinor != b.AmountMinor {
		d.Reasons = append(d.Reasons, "AMOUNT_MINOR")
	}
	if a.Currency != b.Currency {
		d.Reasons = append(d.Reasons, "CURRENCY")
	}
	if a.Quantity != b.Quantity {
		d.Reasons = append(d.Reasons, "QUANTITY")
	}
	if a.SecurityID != b.SecurityID {
		d.Reasons = append(d.Reasons, "SECURITY_ID")
	}
	if a.Side != b.Side {
		d.Reasons = append(d.Reasons, "SIDE")
	}
	if a.Status != b.Status {
		d.Reasons = append(d.Reasons, "STATUS")
	}
	if len(d.Reasons) == 0 {
		d.Kind = "M"
		return d
	}
	d.Kind = "D"
	if a.Currency == b.Currency {
		aa, _ := domain.Parse(a.AmountMinor)
		bb, _ := domain.Parse(b.AmountMinor)
		d.DeltaMinor = aa.Sub(bb).String()
	}
	return d
}
