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
