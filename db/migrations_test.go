package db

import (
	"fmt"
	"strings"
	"testing"
)

// Production applies the embedded files in lexical order. The isolated
// PostgreSQL single-user runner also needs each file to be one input record.
func TestEmbeddedSequence(t *testing.T) {
	files, err := SQL.ReadDir("migrations")
	if err != nil || len(files) == 0 {
		t.Fatal("no migration files", err)
	}
	for i, file := range files {
		name := file.Name()
		if !strings.HasPrefix(name, fmt.Sprintf("%03d_", i+1)) {
			t.Errorf("%s does not match version %03d", name, i+1)
		}
		body, err := SQL.ReadFile("migrations/" + name)
		if err != nil {
			t.Fatal(err)
		}
		sql := strings.TrimSpace(string(body))
		if sql == "" || !strings.HasSuffix(sql, ";") || strings.Contains(sql, ";\n\n") {
			t.Errorf("%s must be one complete single-user input, remove blank lines after semicolons", name)
		}
	}
}
