package reconcile

import (
	"bufio"
	"bytes"
	"container/heap"
	"crypto/sha256"
	"hash"
	"io"
	"os"
	"strconv"
	"strings"
)

type reader struct {
	source runFile
	f      *os.File
	stream *bufio.Reader
	digest hash.Hash
	value  string
	last   string
}

func openRun(r runFile) (*reader, error) {
	f, err := OpenFile(r.path)
	if err != nil {
		return nil, err
	}
	h := sha256.New()
	return &reader{source: r, f: f, stream: bufio.NewReaderSize(io.TeeReader(f, h), 64<<10), digest: h}, nil
}
func (r *reader) close() {
	if r.f != nil {
		r.f.Close()
		r.f = nil
	}
}
func (r *reader) advance() error {
	if r.f == nil {
		return io.EOF
	}
	b, e := r.stream.ReadSlice('\n')
	if e == io.EOF && (len(b) > 0 || !bytes.Equal(r.source.sum[:], r.digest.Sum(nil))) {
		return &Error{Code: "INVARIANT_FAILED"}
	}
	if e != nil {
		return e
	}
	r.value = string(b[:len(b)-1])
	return nil
}

type cursors []*reader

func (h cursors) Len() int           { return len(h) }
func (h cursors) Less(i, j int) bool { return h[i].value < h[j].value }
func (h cursors) Swap(i, j int)      { h[i], h[j] = h[j], h[i] }
func (h *cursors) Push(x any)        { *h = append(*h, x.(*reader)) }
func (h *cursors) Pop() any          { x := (*h)[len(*h)-1]; *h = (*h)[:len(*h)-1]; return x }
func (w *workspace) merge(runs []runFile) (runFile, error) {
	if len(runs) == 1 {
		return runs[0], nil
	}
	out, err := w.writeRun(func(emit func(string) error) error {
		q := cursors{}
		for _, file := range runs {
			r, e := openRun(file)
			if e != nil {
				return e
			}
			defer r.close()
			if err := r.advance(); err != nil {
				return err
			}
			q = append(q, r)
		}
		heap.Init(&q)
		for len(q) > 0 {
			r := q[0]
			if err := emit(r.value); err != nil {
				return err
			}
			if err := r.advance(); err == io.EOF {
				heap.Pop(&q)
			} else if err != nil {
				return err
			} else {
				heap.Fix(&q, 0)
			}
		}
		return nil
	})
	if err != nil {
		return out, err
	}
	for _, r := range runs {
		if e := os.Remove(r.path); e != nil {
			return out, e
		}
		w.used -= r.size
	}
	return out, nil
}

func (t Trade) rowKey() string { return t.Market + "\t" + t.TradeID + "\t" + t.SubID }
func (t Trade) encode() string {
	return strings.Join([]string{t.Market, t.TradeID, t.SubID, t.SecurityID, t.Side, t.Quantity, t.AmountMinor, t.Currency, t.Status, strconv.Itoa(t.PartNo), strconv.FormatInt(t.Line, 10)}, "\t")
}
func (r *reader) nextTrade(source string) (*Trade, error) {
	if err := r.advance(); err == io.EOF {
		return nil, nil
	} else if err != nil {
		return nil, err
	}
	f := strings.Split(r.value, "\t")
	if len(f) != 11 {
		return nil, &Error{Code: "INVARIANT_FAILED"}
	}
	p, e1 := strconv.Atoi(f[9])
	l, e2 := strconv.ParseInt(f[10], 10, 64)
	if e1 != nil || e2 != nil {
		return nil, &Error{Code: "INVARIANT_FAILED"}
	}
	t := &Trade{Market: f[0], TradeID: f[1], SubID: f[2], SecurityID: f[3], Side: f[4], Quantity: f[5], AmountMinor: f[6], Currency: f[7], Status: f[8], PartNo: p, Line: l}
	key := t.rowKey()
	if r.last == key {
		return nil, &Error{Source: source, Code: "DUPLICATE_KEY", PartNo: p, Line: l}
	}
	if r.last > key {
		return nil, &Error{Source: source, Code: "INVARIANT_FAILED", PartNo: p, Line: l}
	}
	r.last = key
	return t, nil
}
