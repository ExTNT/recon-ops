// Package fixtures records the exact synthetic input bytes used by the acceptance tests.
package fixtures

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

func Pair(t testing.TB, dirA, dirB string) map[string]string {
	t.Helper()
	inputs := make(map[string]string, 4)
	for src, dir := range map[string]string{"A": dirA, "B": dirB} {
		for _, name := range []string{"manifest.json", "trades-001.csv"} {
			data, err := os.ReadFile(filepath.Join(dir, name))
			if err != nil {
				t.Fatal(err)
			}
			inputs[src+"/"+name] = fmt.Sprintf("%x", sha256.Sum256(data))
		}
	}
	return inputs
}

func LogInputs(t testing.TB, caseID string, pairs map[string]map[string]string) {
	t.Helper()
	data, err := json.Marshal(pairs)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("INPUTS %s %s", caseID, data)
}
