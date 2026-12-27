package domain

import (
	"errors"
	"time"
)

// BusinessDate is the intersection of the wire date format and PostgreSQL's
// positive-year calendar. Neither alternate SQL date spellings nor year 0 qualify.
func BusinessDate(s string) bool {
	d, e := time.Parse(time.DateOnly, s)
	return e == nil && d.Year() > 0 && d.Format(time.DateOnly) == s
}

var errClock = errors.New("invalid or ambiguous local business time")

// Window resolves local calendar labels, including overnight deadlines. Decide
// the deadline's civil date before resolving either wall time, so a transition
// on the arrival day cannot change an otherwise valid next-day deadline.
func Window(date, arrival, deadline string, zone *time.Location) (time.Time, time.Time, error) {
	if zone == nil || !BusinessDate(date) {
		return time.Time{}, time.Time{}, errClock
	}
	a, e := instant(date, arrival, zone)
	if e != nil {
		return time.Time{}, time.Time{}, e
	}
	if deadline <= arrival {
		d, _ := time.Parse(time.DateOnly, date)
		next := d.AddDate(0, 0, 1)
		if next.Year() > 9999 {
			return time.Time{}, time.Time{}, errClock
		}
		date = next.Format(time.DateOnly)
	}
	b, e := instant(date, deadline, zone)
	if e != nil || !b.After(a) {
		return time.Time{}, time.Time{}, errClock
	}
	return a, b, nil
}

func instant(date, clock string, zone *time.Location) (time.Time, error) {
	const layout = "2006-01-02 15:04"
	text := date + " " + clock
	t, err := time.ParseInLocation(layout, text, zone)
	if err != nil || t.Format(layout) != text {
		return time.Time{}, errClock
	}
	// Go selects one offset when the clock repeats. Check the offsets on
	// either side of the actual zone interval, including half-hour shifts.
	_, offset := t.Zone()
	start, end := t.ZoneBounds()
	repeated := func(other time.Time) bool {
		_, different := other.Zone()
		return offset != different && t.Add(time.Duration(offset-different)*time.Second).Format(layout) == text
	}
	if !start.IsZero() && repeated(start.Add(-time.Second)) || !end.IsZero() && repeated(end) {
		return time.Time{}, errClock
	}
	return t, nil
}
