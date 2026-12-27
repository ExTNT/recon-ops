package calendar

import (
	"errors"
	"recon/internal/config"
	"time"
)

type Day struct {
	Open              bool
	Arrival, Deadline time.Time
}

func Resolve(c config.Rule, date string) (Day, error) {
	kind, ok := c.Calendar[date]
	if !ok {
		return Day{}, errors.New("MISSING_CALENDAR")
	}
	if kind == "CLOSED" {
		return Day{}, nil
	}
	zone, e := time.LoadLocation(c.Timezone)
	if e != nil {
		return Day{}, e
	}
	if kind == "OPEN" {
		kind = c.Arrival
	}
	parse := func(s string) (time.Time, error) { return time.ParseInLocation("2006-01-02 15:04", date+" "+s, zone) }
	a, e := parse(kind)
	if e != nil {
		return Day{}, e
	}
	b, e := parse(c.Deadline)
	if e != nil {
		return Day{}, e
	}
	if !b.After(a) {
		b = b.AddDate(0, 0, 1)
	}
	return Day{true, a, b}, nil
}
