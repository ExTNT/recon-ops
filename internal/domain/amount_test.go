package domain

import (
	"strings"
	"testing"
)

func TestAmount(t *testing.T) {
	max := strings.Repeat("9", 38)
	n, e := Parse(max)
	if e != nil || n.String() != max {
		t.Fatal(e)
	}
	one, e := Parse("1")
	if e != nil {
		t.Fatal(e)
	}
	if _, e = n.Add(one); e == nil {
		t.Fatal("silent overflow")
	}
	for _, x := range []string{"", "+1", "0.0", "-1", "1e2", "00", " 3", "0\t", "１２", "1" + max} {
		if _, e := Parse(x); e == nil {
			t.Errorf("accepted %q", x)
		}
	}
	z, _ := Parse("0")
	if z.Sub(n).String() != "-"+max {
		t.Fatal("signed subtraction")
	}
}
