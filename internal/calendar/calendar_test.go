package calendar

import (
	"recon/internal/config"
	"testing"
)

func TestMidnight(t *testing.T) {
	c := config.Rule{Timezone: "Asia/Shanghai", Arrival: "23:20", Deadline: "01:00", Calendar: map[string]string{"2026-12-18": "OPEN", "2026-12-19": "CLOSED", "2026-12-20": "12:30"}}
	d, e := Resolve(c, "2026-12-18")
	if e != nil || !d.Open || d.Deadline.Day() != 19 || d.Arrival.Day() != 18 {
		t.Fatal(d, e)
	}
	if d, e = Resolve(c, "2026-12-19"); d.Open || e != nil {
		t.Fatal(d, e)
	}
	if d, e = Resolve(c, "2026-12-20"); e != nil || d.Arrival.Hour() != 12 {
		t.Fatal(d, e)
	}
	if _, e = Resolve(c, "2026-12-21"); e == nil {
		t.Fatal("missing calendar")
	}
}

func TestLocalDeadlineTransition(t *testing.T) {
	c := config.Rule{Timezone: "America/New_York", Arrival: "18:00", Deadline: "02:30", Calendar: map[string]string{"2026-03-07": "OPEN", "2026-03-08": "OPEN", "2026-11-01": "01:30"}}
	for _, day := range []string{"2026-03-07", "2026-11-01"} {
		if _, err := Resolve(c, day); err == nil {
			t.Errorf("silent change of approved time on %s", day)
		}
	}
	d, e := Resolve(c, "2026-03-08")
	if e != nil || d.Deadline.Format("2006-01-02 15:04 MST") != "2026-03-09 02:30 EDT" {
		t.Fatalf("wrong post-transition deadline %v %v", d, e)
	}
	// Half-hour DST transitions must not be treated as whole hours.
	c.Timezone = "Australia/Lord_Howe"
	c.Calendar = map[string]string{"2026-04-05": "01:45", "2026-10-04": "02:10"}
	for day := range c.Calendar {
		if _, err := Resolve(c, day); err == nil {
			t.Errorf("accepted ambiguous clock on %s", day)
		}
	}
}
