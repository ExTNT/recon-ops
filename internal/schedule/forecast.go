package schedule

import (
	"cmp"
	"container/heap"
	"math/bits"
	"slices"
	"time"
)

// No projections outside the observation window are published as exact
// timestamps. The lower bound alone can still prove a deadline is at risk.
const forecastWindow = 30 * 24 * time.Hour

type baseline struct {
	Samples             int
	Rows, Micros, Floor int64
}

type work struct {
	ID, Version, Rows int64
	Ready, Deadline   time.Time
	// Set only for an attempt with a current non-expired lease.
	Started time.Time
}

type projection struct {
	ID      int64      `json:"id"`
	Version int64      `json:"version"`
	Rows    int64      `json:"input_rows"`
	Finish  *time.Time `json:"projected_at"`
	Beyond  bool       `json:"beyond_window"`
	State   string     `json:"status"`
}

func (b baseline) duration(rows int64) time.Duration {
	// Round up to a database microsecond without overflowing on a large
	// input and a very slow previous run. A zero-trade batch still seals a
	// report, so apply the shortest measured service time as the floor.
	hi, lo := bits.Mul64(uint64(rows), uint64(b.Micros))
	if hi >= uint64(b.Rows) {
		return forecastWindow + time.Microsecond
	}
	us, rem := bits.Div64(hi, lo, uint64(b.Rows))
	if us > uint64(forecastWindow.Microseconds()) || b.Floor > forecastWindow.Microseconds() {
		return forecastWindow + time.Microsecond
	}
	if rem > 0 {
		us++
	}
	return time.Duration(max(us, uint64(b.Floor))) * time.Microsecond
}

type byDeadline []work

func (q byDeadline) Len() int { return len(q) }
func (q byDeadline) Less(i, j int) bool {
	if q[i].Deadline.Equal(q[j].Deadline) {
		return q[i].ID < q[j].ID
	}
	return q[i].Deadline.Before(q[j].Deadline)
}
func (q byDeadline) Swap(i, j int) { q[i], q[j] = q[j], q[i] }
func (q *byDeadline) Push(x any)   { *q = append(*q, x.(work)) }
func (q *byDeadline) Pop() any {
	tail := len(*q) - 1
	x := (*q)[tail]
	*q = (*q)[:tail]
	return x
}

// project simulates the non-preemptive Claim ordering at each future free
// slot. Backoff times and deadlines can change eligibility between slots.
// This is a snapshot of known work, not a prediction of future arrivals.
func project(now time.Time, b baseline, jobs []work) map[int64]projection {
	out := make(map[int64]projection, len(jobs))
	slot := now
	end := now.Add(forecastWindow)
	known := b.Samples > 0 && b.Rows > 0 && b.Micros > 0 && b.Floor > 0
	forecast := func(w work) {
		p := projection{ID: w.ID, Version: w.Version, Rows: w.Rows, State: "NO_HISTORY"}
		if known {
			cost := b.duration(w.Rows)
			if !w.Started.IsZero() {
				// Elapsed time can only be deducted within the measured
				// budget. A job already past that budget gets a fresh one.
				elapsed := now.Sub(w.Started)
				if elapsed > 0 && elapsed < cost && cost <= forecastWindow {
					cost -= elapsed
				}
			}
			if !slot.After(end) {
				slot = slot.Add(cost)
			}
			if slot.After(end) {
				p.Beyond = true
				p.State = "OUT_OF_WINDOW"
				if !w.Deadline.After(end) {
					p.State = "AT_RISK"
				}
			} else {
				stamp := slot
				p.Finish = &stamp
				p.State = "ON_TIME"
				if stamp.After(w.Deadline) {
					p.State = "AT_RISK"
				}
			}
		}
		if now.After(w.Deadline) {
			p.State = "OVERDUE"
		}
		out[w.ID] = p
	}
	waiting := make([]work, 0, len(jobs))
	for _, w := range jobs {
		if w.Started.IsZero() {
			waiting = append(waiting, w)
		} else {
			forecast(w)
		}
	}
	slices.SortFunc(waiting, func(a, b work) int {
		if c := a.Ready.Compare(b.Ready); c != 0 {
			return c
		}
		return cmp.Compare(a.ID, b.ID)
	})
	var ready, late byDeadline
	for len(waiting)+len(ready)+len(late) > 0 {
		if len(ready)+len(late) == 0 && waiting[0].Ready.After(slot) {
			slot = waiting[0].Ready
		}
		for len(waiting) > 0 && !waiting[0].Ready.After(slot) {
			heap.Push(&ready, waiting[0])
			waiting = waiting[1:]
		}
		for len(ready) > 0 && ready[0].Deadline.Before(slot) {
			heap.Push(&late, heap.Pop(&ready))
		}
		if len(ready) > 0 {
			forecast(heap.Pop(&ready).(work))
		} else {
			forecast(heap.Pop(&late).(work))
		}
	}
	return out
}
