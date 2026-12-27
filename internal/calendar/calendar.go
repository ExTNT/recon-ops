package calendar

import (
	"errors"
	"recon/internal/config"
	"recon/internal/domain"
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
	arrival, deadline, err := domain.Window(date, kind, c.Deadline, zone)
	if err != nil {
		return Day{}, err
	}
	return Day{Open: true, Arrival: arrival, Deadline: deadline}, nil
}
