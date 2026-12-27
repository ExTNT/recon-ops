package db

import "embed"

//go:embed migrations/*.sql
var SQL embed.FS
