package main

import (
	"recon/internal/reconcile"
	"testing"
)

func TestGenerate(t *testing.T) {
	for _, mode := range []string{"all", "match", "mixed", "skew"} {
		dir := t.TempDir() + "/data"
		c := config{input: dir, scope: "PERF01", day: "2026-12-18", mode: mode, rows: 201, parts: 7, version: 1}
		if e := generate(c); e != nil {
			t.Fatal(e)
		}
		if e := generate(c); e == nil {
			t.Fatal("overwrote test input")
		}
		s, e := reconcile.Run(t.Context(), reconcile.Request{ScopeID: c.scope, BusinessDate: c.day, DirA: dir + "/A", DirB: dir + "/B"}, reconcile.Options{}, reconcile.Sink{})
		if e != nil || s.CountA != c.rows || s.CountB != c.rows || s.Different != c.expected() || !s.Conserved {
			t.Fatal(mode, e, s)
		}
	}
}
