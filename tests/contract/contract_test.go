package contract

import (
	"encoding/json"
	"os"
	"recon/contracts"
	"strings"
	"testing"
)

func TestAllowlist(t *testing.T) {
	b, e := os.ReadFile("../../contracts/openapi.yaml")
	if e != nil {
		t.Fatal(e)
	}
	var doc struct {
		Paths map[string]map[string]struct {
			Roles  string `json:"x-roles"`
			Fields string `json:"x-fields"`
		}
	}
	if e = json.Unmarshal(b, &doc); e != nil {
		t.Fatal(e)
	}
	n := 0
	for path, routes := range doc.Paths {
		if strings.HasPrefix(path, "/v1/") {
			for method, d := range routes {
				k := strings.ToUpper(method) + " " + path
				op, ok := contracts.Operations[k]
				n++
				if !ok || op.Roles != d.Roles || op.Fields != d.Fields {
					t.Fatal(k)
				}
				if method == "post" && path != "/v1/sessions" && op.Roles == "" {
					t.Fatal("unprotected write", k)
				}
			}
		}
	}
	if n != len(contracts.Operations) || n < 32 {
		t.Fatal(n)
	}
}
