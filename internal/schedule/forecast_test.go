package schedule

import (
	"math"
	"testing"
	"time"
)

func TestEstimateQueue(t *testing.T) {
	t0 := time.Date(2026, 12, 18, 10, 0, 0, 0, time.UTC)
	at := func(seconds int) time.Time { return t0.Add(time.Duration(seconds) * time.Second) }
	rate := baseline{Samples: 3, Rows: 1200, Micros: 12_000_000, Floor: 500_000}
	// A valid running lease reserves the only slot, even when already late.
	// #5 is in backoff. #3 misses its deadline while #4 is running, so it
	// drops behind #6. Older work follows the claim order of deadline, id.
	tasks := []work{
		{ID: 6, Rows: 300, Ready: at(0), Deadline: at(40)},
		{ID: 3, Rows: 300, Ready: at(0), Deadline: at(8)},
		{ID: 2, Rows: 100, Ready: at(0), Deadline: at(-3)},
		{ID: 1, Rows: 600, Ready: at(-8), Deadline: at(-8), Started: at(-2)},
		{ID: 4, Rows: 500, Ready: at(0), Deadline: at(7)},
		{ID: 5, Rows: 0, Ready: at(25), Deadline: at(28)},
	}
	got := project(t0, rate, tasks)
	if len(got) != len(tasks) {
		t.Fatal(got)
	}
	for _, want := range []struct {
		id    int64
		eta   time.Time
		state string
	}{
		{1, at(4), "OVERDUE"}, {2, at(13), "OVERDUE"}, {3, at(16), "AT_RISK"},
		{4, at(9), "AT_RISK"}, {5, at(25).Add(time.Second / 2), "ON_TIME"}, {6, at(12), "ON_TIME"},
	} {
		item := got[want.id]
		if item.Finish == nil || !item.Finish.Equal(want.eta) || item.State != want.state {
			t.Errorf("job %d got %v %s, expected %v %s", want.id, item.Finish, item.State, want.eta, want.state)
		}
	}
}

func TestProjectionBoundary(t *testing.T) {
	at := time.Date(2026, 12, 18, 10, 0, 0, 0, time.UTC)
	task := work{ID: 2, Rows: 2, Ready: at, Deadline: at.Add(667 * time.Microsecond)}
	second := work{ID: 1, Rows: 2, Ready: at, Deadline: task.Deadline}
	tasks := []work{task, second}
	// Forecast precision follows the PostgreSQL clock. Exact completion on
	// the deadline is valid. A sample-free node cannot assert a finish time.
	for _, p := range project(at, baseline{}, tasks) {
		if p.Finish != nil || p.State != "NO_HISTORY" {
			t.Fatal(p)
		}
	}
	base := baseline{Samples: 1, Rows: 3000, Micros: 1_000_000, Floor: 1}
	ps := project(at, base, tasks)
	if ps[1].Finish == nil || !ps[1].Finish.Equal(task.Deadline) || ps[1].State != "ON_TIME" || ps[2].State != "AT_RISK" {
		t.Fatal(ps)
	}
	// Very slow processing must never wrap around to an imminent finish.
	slow := baseline{Samples: 1, Rows: 1, Micros: time.Hour.Microseconds(), Floor: 1}
	task.Rows = 200_000_000
	p := project(at, slow, []work{task})[task.ID]
	if p.State != "AT_RISK" || p.Finish != nil || !p.Beyond {
		t.Fatal(p)
	}
	slow.Micros = math.MaxInt64
	if slow.duration(task.Rows) <= forecastWindow {
		t.Fatal("overflow produced a plausible duration")
	}
	// An active job whose duration already exceeds its estimate still holds
	// the worker. A number of generated differences cannot prove progress.
	task.Rows = 3000
	task.Started = at.Add(-2 * time.Hour)
	p = project(at, base, []work{task})[task.ID]
	if p.Finish == nil || !p.Finish.Equal(at.Add(time.Second)) {
		t.Fatal(p)
	}
}
