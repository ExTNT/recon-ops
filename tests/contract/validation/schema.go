// Package validation checks test exchanges against the released OpenAPI document.
// It is a test dependency only. No external schema downloads or requests are required.
package validation

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"

	"github.com/santhosh-tekuri/jsonschema/v6"
)

const specURL = "https://recon.invalid/openapi.json"
const specPath = "../../contracts/openapi.yaml"

var compiler = sync.OnceValues(func() (*jsonschema.Compiler, error) {
	data, err := os.ReadFile(specPath)
	if err != nil {
		return nil, err
	}
	var spec any
	if err := json.Unmarshal(data, &spec); err != nil {
		return nil, err
	}
	c := jsonschema.NewCompiler()
	c.DefaultDraft(jsonschema.Draft2020)
	c.AssertFormat()
	return c, c.AddResource(specURL, spec)
})
var mu sync.Mutex

func Schema(t testing.TB, fragments ...string) *jsonschema.Schema {
	t.Helper()
	c, err := compiler()
	if err != nil {
		t.Fatal(err)
	}
	path := specURL + "#"
	for _, segment := range fragments {
		path += "/" + strings.NewReplacer("~", "~0", "/", "~1").Replace(segment)
	}
	mu.Lock()
	defer mu.Unlock()
	s, err := c.Compile(path)
	if err != nil {
		t.Fatalf("invalid contract at %s: %v", path, err)
	}
	return s
}

// Only print field names and schema locations. Failures can contain credentials.
func check(t testing.TB, raw []byte, fragments ...string) {
	t.Helper()
	var obj any
	if err := json.Unmarshal(raw, &obj); err != nil {
		t.Fatalf("%v: invalid JSON", fragments)
	}
	if err := Schema(t, fragments...).Validate(obj); err != nil {
		if v, ok := err.(*jsonschema.ValidationError); ok {
			for len(v.Causes) > 0 {
				v = v.Causes[0]
			}
			t.Fatalf("%v: field %s fails %s (%T)", fragments, strings.Join(v.InstanceLocation, "/"), v.SchemaURL, v.ErrorKind)
		}
		t.Fatalf("%v: schema mismatch", fragments)
	}
}

func Exchange(t testing.TB, r *http.Request, payload string, w *httptest.ResponseRecorder) {
	t.Helper()
	method, path, found := strings.Cut(r.Pattern, " ")
	if !found {
		t.Fatal("request has no registered Go route")
	}
	verb := strings.ToLower(method)
	if w.Code < 300 && verb == "post" && path != "/v1/uploads" {
		check(t, []byte(payload), "paths", path, verb, "requestBody", "content", "application/json", "schema")
	}
	if w.Header().Get("X-Request-ID") == "" || !strings.Contains(w.Header().Get("Cache-Control"), "no-store") {
		t.Fatalf("missing tracing or cache control for %s", r.Pattern)
	}
	if path == "/v1/reports/{id}/download" && w.Code == 200 {
		if w.Header().Get("Content-Type") != "application/zip" || w.Header().Get("Content-Disposition") == "" {
			t.Fatal("missing download metadata")
		}
		return
	}
	if !strings.HasPrefix(w.Header().Get("Content-Type"), "application/json") {
		t.Fatalf("invalid content type on %s", r.Pattern)
	}
	check(t, w.Body.Bytes(), "paths", path, verb, "responses", fmt.Sprint(w.Code), "content", "application/json", "schema")
}
