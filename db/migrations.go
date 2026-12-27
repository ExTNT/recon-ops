package db

import "embed"

//go:embed migrations/*.sql
var SQL embed.FS

// ActivationSQL is also executed by the operator scripts before reviewing
// a deployment. Always use the same representation inside the final lock.
//
//go:embed activation.sql
var ActivationSQL string

// ReportBindingsSQL has no caller-supplied filters. Consumers constrain
// candidate_id and scope_id inside their authorization queries.
//
//go:embed report-bindings.sql
var ReportBindingsSQL string
