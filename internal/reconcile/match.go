package reconcile

import (
	"context"
	"os"
)

func Run(ctx context.Context, req Request, opts Options, sink Sink) (Summary, error) {
	var s Summary
	w, e := newWork(ctx, opts)
	if e != nil {
		return s, e
	}
	defer os.RemoveAll(w.WorkDir)
	ctrl := newControls(w)
	var inputs [2]*reader
	for index, dir := range []string{req.DirA, req.DirB} {
		sort := sorter{w: w}
		side := []string{"A", "B"}[index]
		digest := []string{req.DigestA, req.DigestB}[index]
		_, sums, err := consume(ctx, dir, req.ScopeID, req.BusinessDate, side, 0, digest, func(t Trade) error {
			if err := ctrl.quantity(index, t); err != nil {
				return err
			}
			return sort.add(t.encode())
		})
		if err != nil {
			return s, err
		}
		ctrl.funds[index] = sums
		for _, money := range sums {
			if index == 0 {
				s.CountA += money.count
			} else {
				s.CountB += money.count
			}
		}
		r, err := sort.finish()
		if err != nil {
			return s, err
		}
		defer r.close()
		inputs[index] = r
	}
	if err := match(ctx, req.ScopeID+"/"+req.BusinessDate+"/", inputs, &s, sink, ctrl); err != nil {
		return s, err
	}
	if err := ctrl.verify(&s, sink); err != nil {
		return s, err
	}
	s.Conserved = true
	s.Result = "MATCHED"
	if s.Different+s.OnlyA+s.OnlyB > 0 {
		s.Result = "DIFF"
	}
	return s, nil
}
func match(ctx context.Context, prefix string, inputs [2]*reader, s *Summary, sink Sink, c *controls) error {
	a, e := inputs[0].nextTrade("A")
	if e != nil {
		return e
	}
	b, e := inputs[1].nextTrade("B")
	if e != nil {
		return e
	}
	for a != nil || b != nil {
		if err := ctx.Err(); err != nil {
			return err
		}
		x, y := a, b
		if x != nil && y != nil {
			ka, kb := x.rowKey(), y.rowKey()
			if ka < kb {
				y = nil
			} else if ka > kb {
				x = nil
			}
		}
		d := compare(prefix, x, y)
		switch d.Kind {
		case "M":
			s.Matched++
		case "D":
			s.Different++
		case "L":
			s.OnlyA++
		case "R":
			s.OnlyB++
		}
		if d.Kind != "M" {
			if err := c.output(d); err != nil {
				return err
			}
			if sink.Difference != nil {
				if err := sink.Difference(d); err != nil {
					return err
				}
			}
		}
		if x != nil {
			a, e = inputs[0].nextTrade("A")
			if e != nil {
				return e
			}
		}
		if y != nil {
			b, e = inputs[1].nextTrade("B")
			if e != nil {
				return e
			}
		}
	}
	return nil
}
