package security

import (
	"net/http/httptest"
	"recon/contracts"
	"recon/internal/httpapi"
	"recon/internal/store/pg"
	"strings"
	"testing"
)

func TestSessionEntropy(t *testing.T) {
	a, b := pg.Token(), pg.Token()
	if len(a) != 64 || len(b) != 64 || a == b || pg.Hash(a) == a {
		t.Fatal("token format")
	}
}
func TestRequestsRejectUnknownFields(t *testing.T) {
	h := httpapi.New(nil)
	for key := range contracts.Operations {
		if !strings.HasPrefix(key, "POST ") || strings.HasSuffix(key, "uploads") {
			continue
		}
		p := strings.Replace(strings.TrimPrefix(key, "POST "), "{id}", "1", 1)
		r := httptest.NewRequest("POST", p, strings.NewReader(`{"proto":false,"password":"private-value"}`))
		r.Header.Set("Authorization", "Bearer "+pg.Token())
		r.Header.Set("Idempotency-Key", "key")
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != 400 || strings.Contains(w.Body.String(), "private-value") {
			t.Fatal(p, w.Code)
		}
	}
}
