package config

import "testing"

func TestFailClosed(t *testing.T) {
	c := Rule{Timezone: "Asia/Shanghai", Start: "2026-12-18", Owner: "ops", Arrival: "18:00", Deadline: "22:00", Mapping: "trade-csv/v1", Calendar: map[string]string{"2026-12-18": "OPEN"}}
	if c.Validate() != nil || c.Enabled("PRODUCTION") || !c.Enabled("SHADOW") {
		t.Fatal(c)
	}
	if Decode([]byte(`{"bad_option":true}`), &c) == nil {
		t.Fatal("ignored option")
	}
	c.Arrival = "24:01"
	if c.Validate() == nil {
		t.Fatal("invalid wall time")
	}
}
func TestAmbiguousJSON(t *testing.T) {
	for _, b := range []string{`{"timezone":"UTC","timezone":"CET"}`, `{"calendar":{"2026-12-18":"OPEN","2026-12-18":"CLOSED"}}`, `{"timezone":"UTC","TimeZone":"CET"}`} {
		var c Rule
		if Decode([]byte(b), &c) == nil {
			t.Errorf("ambiguous JSON %s", b)
		}
	}
}
