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

func TestApprovedCalendarIsUnambiguous(t *testing.T) {
	policy := Rule{Timezone: "America/New_York", Start: "2026-03-08", Owner: "ops", Arrival: "18:00", Deadline: "22:00", Mapping: "trade-csv/v1", Calendar: map[string]string{"2026-03-08": "OPEN"}}
	if err := policy.Validate(); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct{ name, start, day, value, deadline string }{
		{"year zero start", "0000-01-01", "2026-03-08", "OPEN", "22:00"},
		{"year zero day", "2026-03-08", "0000-01-01", "OPEN", "22:00"},
		{"skipped arrival", "2026-03-08", "2026-03-08", "02:30", "22:00"},
		{"repeated arrival", "2026-11-01", "2026-11-01", "01:30", "22:00"},
		{"skipped overnight deadline", "2026-03-07", "2026-03-07", "OPEN", "02:30"},
		{"repeated overnight deadline", "2026-10-31", "2026-10-31", "OPEN", "01:30"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			rule := policy
			rule.Start = tc.start
			rule.Calendar = map[string]string{tc.day: tc.value}
			rule.Deadline = tc.deadline
			if rule.Validate() == nil {
				t.Fatal("accepted an invalid or ambiguous business schedule")
			}
		})
	}
	policy.Deadline = "02:30"
	if err := policy.Validate(); err != nil {
		t.Fatalf("the next day's deadline is valid: %v", err)
	}
	policy.Calendar = map[string]string{"2026-11-01": "CLOSED"}
	policy.Arrival = "01:30"
	if err := policy.Validate(); err != nil {
		t.Fatal("closed days have no arrival", err)
	}
}
