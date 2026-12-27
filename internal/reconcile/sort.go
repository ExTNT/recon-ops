package reconcile

import (
	"bufio"
	"context"
	"crypto/sha256"
	"io"
	"os"
	"slices"
)

const (
	DefaultChunkBytes = 32 << 20
	DefaultDiskBytes  = 16 << 30
	DefaultFanIn      = 12
)

type Options struct {
	WorkDir    string
	ChunkBytes int64
	DiskBytes  int64
	FanIn      int
	// Optional for resource telemetry. Invoked on a new high-water mark per run.
	Peak func(int64)
}

type workspace struct {
	Options
	ctx        context.Context
	used, peak int64
}

func newWork(ctx context.Context, o Options) (*workspace, error) {
	if o.ChunkBytes == 0 {
		o.ChunkBytes = DefaultChunkBytes
	}
	if o.DiskBytes == 0 {
		o.DiskBytes = DefaultDiskBytes
	}
	if o.FanIn == 0 {
		o.FanIn = DefaultFanIn
	}
	if o.ChunkBytes < 1 || o.ChunkBytes > 1<<30 || o.DiskBytes < 1 || o.FanIn < 2 || o.FanIn > 48 {
		return nil, &Error{Code: "RESOURCE_LIMIT"}
	}
	dir, err := os.MkdirTemp(o.WorkDir, ".recon-")
	if err != nil {
		return nil, err
	}
	o.WorkDir = dir
	return &workspace{Options: o, ctx: ctx}, nil
}

type runFile struct {
	path string
	size int64
	sum  [32]byte
}

func (w *workspace) writeRun(produce func(func(string) error) error) (runFile, error) {
	var out runFile
	if err := w.ctx.Err(); err != nil {
		return out, err
	}
	f, e := os.CreateTemp(w.WorkDir, "chunk-")
	if e != nil {
		return out, e
	}
	out.path = f.Name()
	h := sha256.New()
	bw := bufio.NewWriterSize(io.MultiWriter(f, h), 128<<10)
	err := produce(func(s string) error {
		if err := w.ctx.Err(); err != nil {
			return err
		}
		n := int64(len(s) + 1)
		if n > w.DiskBytes-w.used {
			return &Error{Code: "RESOURCE_LIMIT"}
		}
		w.used += n
		out.size += n
		if _, err := bw.WriteString(s); err != nil {
			return err
		}
		return bw.WriteByte('\n')
	})
	if err == nil {
		err = bw.Flush()
	}
	if e = f.Close(); err == nil {
		err = e
	}
	if err != nil {
		return out, err
	}
	copy(out.sum[:], h.Sum(nil))
	if w.used > w.peak {
		w.peak = w.used
		if w.Peak != nil {
			w.Peak(w.peak)
		}
	}
	return out, nil
}

// At most fan-in minus one runs survive at each level. Tiny chunk limits
// exercise the same merge path without retaining an unbounded path list.
type sorter struct {
	w      *workspace
	rows   []string
	bytes  int64
	levels [][]runFile
}

func (s *sorter) add(value string) error {
	s.bytes += int64(len(value)) + 32
	s.rows = append(s.rows, value)
	if s.bytes >= s.w.ChunkBytes {
		return s.flush()
	}
	return nil
}
func (s *sorter) flush() error {
	if len(s.rows) == 0 {
		return nil
	}
	slices.Sort(s.rows)
	run, e := s.w.writeRun(func(emit func(string) error) error {
		for _, row := range s.rows {
			if err := emit(row); err != nil {
				return err
			}
		}
		return nil
	})
	clear(s.rows)
	s.rows = s.rows[:0]
	s.bytes = 0
	if e != nil {
		return e
	}
	for level := 0; ; level++ {
		if level == len(s.levels) {
			s.levels = append(s.levels, nil)
		}
		s.levels[level] = append(s.levels[level], run)
		if len(s.levels[level]) < s.w.FanIn {
			return nil
		}
		run, e = s.w.merge(s.levels[level])
		if e != nil {
			return e
		}
		s.levels[level] = nil
	}
}
func (s *sorter) finish() (*reader, error) {
	if err := s.flush(); err != nil {
		return nil, err
	}
	s.rows = nil
	var rem []runFile
	for _, runs := range s.levels {
		rem = append(rem, runs...)
		if len(rem) >= s.w.FanIn {
			merged, e := s.w.merge(rem[:s.w.FanIn])
			if e != nil {
				return nil, e
			}
			rem = append(rem[s.w.FanIn:], merged)
		}
	}
	if len(rem) == 0 {
		return &reader{}, nil
	}
	run, err := s.w.merge(rem)
	if err != nil {
		return nil, err
	}
	return openRun(run)
}
