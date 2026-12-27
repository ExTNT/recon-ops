package main

import (
	"bufio"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"recon/internal/reconcile"
	"syscall"
)

func check(args []string) int {
	flags := flag.NewFlagSet("check", flag.ContinueOnError)
	scope := flags.String("scope", "", "scope_id")
	date := flags.String("business-date", "", "ISO business date")
	root := flags.String("input", "", "root containing A/ and B/")
	summary := flags.Bool("summary-only", false, "omit difference list")
	opts := reconcile.Options{}
	flags.StringVar(&opts.WorkDir, "work-dir", "", "private scratch parent")
	flags.Int64Var(&opts.ChunkBytes, "chunk-bytes", reconcile.DefaultChunkBytes, "sort chunk budget")
	flags.Int64Var(&opts.DiskBytes, "disk-bytes", reconcile.DefaultDiskBytes, "sort workspace budget")
	flags.IntVar(&opts.FanIn, "fan-in", reconcile.DefaultFanIn, "maximum merge width")
	if e := flags.Parse(args); e != nil || flags.NArg() != 0 || *scope == "" || *date == "" || *root == "" {
		return 2
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	req := reconcile.Request{ScopeID: *scope, BusinessDate: *date, DirA: filepath.Join(*root, "A"), DirB: filepath.Join(*root, "B")}
	sink := reconcile.Sink{}
	var spool *os.File
	var buf *bufio.Writer
	if !*summary {
		var e error
		spool, e = os.CreateTemp(opts.WorkDir, ".check-")
		if e != nil {
			return checkError(e)
		}
		defer spool.Close()
		if e = os.Remove(spool.Name()); e != nil {
			return checkError(e)
		}
		buf = bufio.NewWriter(spool)
		var used int64
		sink.Difference = func(d reconcile.Difference) error {
			b, err := json.Marshal(d)
			if err != nil {
				return err
			}
			if used > 0 {
				if err := buf.WriteByte(','); err != nil {
					return err
				}
			}
			used += int64(len(b)) + 1
			if used > opts.DiskBytes {
				return &reconcile.Error{Code: "RESOURCE_LIMIT"}
			}
			_, e := buf.Write(b)
			return e
		}
	}
	result, err := reconcile.Run(ctx, req, opts, sink)
	if err != nil {
		return checkError(err)
	}
	if *summary {
		if err = json.NewEncoder(os.Stdout).Encode(result); err != nil {
			return checkError(err)
		}
		return 0
	}
	if err = buf.Flush(); err != nil {
		return checkError(err)
	}
	if _, err = spool.Seek(0, io.SeekStart); err != nil {
		return checkError(err)
	}
	b, err := json.Marshal(result)
	if err != nil {
		return checkError(err)
	}
	if _, err = fmt.Fprintf(os.Stdout, "%s,\"differences\":[", b[:len(b)-1]); err != nil {
		return checkError(err)
	}
	if _, err = io.Copy(os.Stdout, spool); err != nil {
		return checkError(err)
	}
	if _, err = fmt.Fprintln(os.Stdout, "]}"); err != nil {
		return checkError(err)
	}
	return 0
}
func checkError(err error) int {
	code := reconcile.Code(err)
	fmt.Fprintln(os.Stderr, code)
	switch code {
	case "INVARIANT_FAILED":
		return 4
	case "STORAGE_ERROR", "RESOURCE_LIMIT", "CANCELLED":
		return 3
	default:
		return 2
	}
}
