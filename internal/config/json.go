package config

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
	"unicode/utf8"
)

// Reject both spelling duplicates and case aliases accepted by encoding/json.
func unambiguous(data []byte) error {
	invalid := errors.New("ambiguous JSON")
	if !utf8.Valid(data) {
		return invalid
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var walk func(int) error
	walk = func(depth int) error {
		if depth > 32 {
			return invalid
		}
		tok, e := d.Token()
		if e != nil {
			return e
		}
		switch tok {
		case json.Delim('{'):
			keys := map[string]bool{}
			for d.More() {
				k, e := d.Token()
				if e != nil {
					return e
				}
				s, ok := k.(string)
				s = strings.ToLower(s)
				if !ok || keys[s] {
					return invalid
				}
				keys[s] = true
				if e = walk(depth + 1); e != nil {
					return e
				}
			}
			_, e = d.Token()
		case json.Delim('['):
			for d.More() {
				if e = walk(depth + 1); e != nil {
					return e
				}
			}
			_, e = d.Token()
		}
		return e
	}
	return walk(0)
}
