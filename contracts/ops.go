package contracts

import (
	_ "embed"
	"encoding/json"
)

//go:embed operations.json
var encoded []byte

type Operation struct {
	Roles, Fields string
	Query         map[string]bool // explicitly permitted name -> required
}

var Operations map[string]Operation

func init() {
	if e := json.Unmarshal(encoded, &Operations); e != nil {
		panic(e)
	}
}
