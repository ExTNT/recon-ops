// Package domain contains the trade-csv/v1 decimal contract. Amount values
// are immutable. The zero value is zero. Inputs use non-negative minor units.
package domain

import (
	"encoding/json"
	"errors"
	"math/big"
)

const Precision = 38

var limit = new(big.Int).Exp(big.NewInt(10), big.NewInt(Precision), nil)
var ErrPrecision = errors.New("decimal exceeds NUMERIC(38,0) or is noncanonical")

type Amount struct{ n big.Int }

func Valid(s string) bool {
	if s == "" || len(s) > Precision || (s[0] == '0' && len(s) != 1) {
		return false
	}
	for i := 0; i < len(s); i++ {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return true
}
func Parse(s string) (Amount, error) {
	var a Amount
	if !Valid(s) {
		return a, ErrPrecision
	}
	a.n.SetString(s, 10)
	return a, nil
}
func (a Amount) String() string               { return a.n.String() }
func (a Amount) MarshalJSON() ([]byte, error) { return json.Marshal(a.String()) }
func (a Amount) Add(b Amount) (Amount, error) {
	var total Amount
	total.n.Add(&a.n, &b.n)
	if total.n.CmpAbs(limit) >= 0 {
		return Amount{}, ErrPrecision
	}
	return total, nil
}

// Sub subtracts two non-negative inputs. Each has already passed Valid.
func (a Amount) Sub(b Amount) Amount {
	var d Amount
	d.n.Sub(&a.n, &b.n)
	return d
}
