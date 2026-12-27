package contract

import (
	"encoding/json"
	"maps"
	"os"
	"recon/contracts"
	"recon/tests/contract/validation"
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
			Parameters []struct {
				Name, In string
				Required bool
			}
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
				query := map[string]bool{}
				for _, param := range d.Parameters {
					if param.In == "query" {
						query[param.Name] = param.Required
					}
				}
				if !maps.Equal(query, op.Query) {
					t.Fatal("query drift", k)
				}
				if method == "post" && path != "/v1/sessions" && op.Roles == "" {
					t.Fatal("unprotected write", k)
				}
			}
		}
	}
	if n != len(contracts.Operations) || n != 41 {
		t.Fatal(n)
	}
}

func TestWriteAndResponseContracts(t *testing.T) {
	data, e := os.ReadFile("../../contracts/openapi.yaml")
	if e != nil {
		t.Fatal(e)
	}
	var doc struct {
		Paths map[string]map[string]struct {
			Parameters []struct{ Name string }
			Events     []string `json:"x-events"`
			Responses  map[string]struct{ Content map[string]json.RawMessage }
		}
	}
	if err := json.Unmarshal(data, &doc); err != nil {
		t.Fatal(err)
	}
	for path, verbs := range doc.Paths {
		if !strings.HasPrefix(path, "/v1/") {
			continue
		}
		for verb, op := range verbs {
			t.Run(verb+path, func(t *testing.T) {
				headers := map[string]bool{}
				for _, p := range op.Parameters {
					headers[p.Name] = true
				}
				if !headers["X-Request-ID"] {
					t.Error("missing trace header")
				}
				if verb == "post" && path != "/v1/sessions" && !headers["Idempotency-Key"] {
					t.Error("missing idempotency key")
				}
				if (verb != "get" || strings.HasSuffix(path, "/download")) && len(op.Events) == 0 {
					t.Error("no event contract")
				}
				if verb == "post" && path != "/v1/uploads" {
					validation.Schema(t, "paths", path, verb, "requestBody", "content", "application/json", "schema")
				}
				for status, response := range op.Responses {
					if status == "200" && strings.HasSuffix(path, "/download") {
						if _, ok := response.Content["application/zip"]; !ok {
							t.Error("zip contract")
						}
						continue
					}
					if _, ok := response.Content["application/json"]; !ok {
						t.Fatalf("%s missing JSON schema", status)
					}
					s := validation.Schema(t, "paths", path, verb, "responses", status, "content", "application/json", "schema")
					if s.Validate(map[string]any{}) == nil {
						t.Fatalf("%s allowed empty response", status)
					}
				}
			})
		}
	}
	if _, ok := doc.Paths["/v1/sessions"]["post"].Responses["429"]; !ok {
		t.Error("missing login rate limit")
	}
	if _, ok := doc.Paths["/v1/reports/{id}/download"]["get"].Responses["405"]; !ok {
		t.Error("missing HEAD protection")
	}
}

func TestConfigAlternatives(t *testing.T) {
	s := validation.Schema(t, "paths", "/v1/config-versions", "post", "requestBody", "content", "application/json", "schema")
	m := map[string]any{"scope_id": "TEST01", "reason": "test"}
	if s.Validate(m) == nil {
		t.Fatal("config or grant is required")
	}
	m["grant"] = map[string]any{"username": "test_ops", "role": "OPS", "enabled": true}
	if err := s.Validate(m); err != nil {
		t.Fatal(err)
	}
	m["config"] = map[string]any{"start": "2026-12-18", "arrival": "18:00", "deadline": "22:00", "owner": "test_ops", "mapping": "trade-csv/v1", "confirmed": false, "timezone": "Asia/Shanghai", "calendar": map[string]any{"2026-12-18": "OPEN"}}
	if s.Validate(m) == nil {
		t.Fatal("config and grant must be mutually exclusive")
	}
	delete(m, "grant")
	if err := s.Validate(m); err != nil {
		t.Fatal(err)
	}
	m["config"].(map[string]any)["calendar"] = map[string]any{"2026-02-30": "OPEN"}
	if s.Validate(m) == nil {
		t.Fatal("invalid calendar day")
	}
}
