package config

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"recon/internal/domain"
	"regexp"
	"strings"
	"time"
	_ "time/tzdata"
)

var ID = regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")

func Decode(b []byte, out any) error {
	if err := unambiguous(b); err != nil {
		return err
	}
	d := json.NewDecoder(bytes.NewReader(b))
	d.DisallowUnknownFields()
	if e := d.Decode(out); e != nil {
		return e
	}
	if d.Decode(new(any)) != io.EOF {
		return errors.New("trailing JSON")
	}
	return nil
}

type Rule struct {
	Timezone  string            `json:"timezone"`
	Start     string            `json:"start"`
	Arrival   string            `json:"arrival"`
	Deadline  string            `json:"deadline"`
	Owner     string            `json:"owner"`
	Mapping   string            `json:"mapping"`
	Calendar  map[string]string `json:"calendar"`
	Confirmed bool              `json:"confirmed"`
	Retention int               `json:"retention_days,omitempty"`
}

func (c Rule) Validate() error {
	if c.Timezone == "" || c.Timezone == "Local" || c.Mapping != "trade-csv/v1" || !ID.MatchString(c.Owner) || len(c.Calendar) == 0 || c.Retention < 0 {
		return errors.New("invalid policy")
	}
	zone, e := time.LoadLocation(c.Timezone)
	if e != nil {
		return e
	}
	check := func(format, value string) bool {
		t, e := time.Parse(format, value)
		return e == nil && t.Format(format) == value
	}
	if !domain.BusinessDate(c.Start) || !check("15:04", c.Arrival) || !check("15:04", c.Deadline) {
		return errors.New("invalid deadline")
	}
	for k, v := range c.Calendar {
		if !domain.BusinessDate(k) || (v != "OPEN" && v != "CLOSED" && !check("15:04", v)) {
			return errors.New("invalid calendar date or time")
		}
		if v == "CLOSED" {
			continue
		}
		if v == "OPEN" {
			v = c.Arrival
		}
		if _, _, err := domain.Window(k, v, c.Deadline, zone); err != nil {
			return err
		}
	}
	return nil
}
func (c Rule) Enabled(mode string) bool {
	return c.Validate() == nil && (mode == "TEST" || mode == "SHADOW" || mode == "PRODUCTION" && c.Confirmed && c.Retention > 0)
}

type Runtime struct {
	DSN, Root, Instance, Boot, Addr, Profile, Version string
	Chunk, Disk                                       int64
	Pool                                              int32
}

func Load(version string) (Runtime, error) {
	c := Runtime{DSN: os.Getenv("RECON_DSN"), Instance: os.Getenv("RECON_INSTANCE"), Root: os.Getenv("RECON_ROOT"), Addr: os.Getenv("RECON_ADDR"), Boot: os.Getenv("RECON_BOOT_ID"), Profile: os.Getenv("RECON_PROFILE"), Version: version}
	for _, pair := range os.Environ() {
		name, _, _ := strings.Cut(pair, "=")
		if strings.HasPrefix(name, "RECON_") {
			switch name {
			case "RECON_DSN", "RECON_ROOT", "RECON_INSTANCE", "RECON_BOOT_ID", "RECON_PROFILE", "RECON_ADDR":
			default:
				return c, errors.New("unknown runtime setting")
			}
		}
	}
	if c.Root == "" {
		c.Root = "/srv/recon"
	}
	if c.Addr == "" {
		c.Addr = ":8080"
	}
	if c.Boot == "" {
		b, e := os.ReadFile("/proc/sys/kernel/random/boot_id")
		if e != nil {
			return c, e
		}
		c.Boot = strings.TrimSpace(string(b))
	}
	if !ID.MatchString(c.Boot) || !ID.MatchString(c.Instance) || c.DSN == "" || !filepath.IsAbs(c.Root) || filepath.Clean(c.Root) != c.Root || c.Root == "/" {
		return c, errors.New("invalid runtime identity or root")
	}
	switch c.Profile {
	case "", "compact":
		c.Pool = 6
		c.Chunk = 16 << 20
		c.Disk = 8 << 30
	case "standard":
		c.Pool = 12
		c.Chunk = 64 << 20
		c.Disk = 32 << 30
	default:
		return c, errors.New("unknown profile")
	}
	return c, nil
}
