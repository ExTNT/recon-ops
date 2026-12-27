package contracts

import (
	_ "embed"
	"encoding/json"
)

//go:embed operations.json
var encoded []byte

type Operation struct{ Roles, Fields string }

var Operations map[string]Operation

func init() {
	if e := json.Unmarshal(encoded, &Operations); e != nil {
		panic(e)
	}
}
