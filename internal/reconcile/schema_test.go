package reconcile

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

// Enforce the shared shape across Go, the example payloads and the offline
// JSON schema, including which members may be absent.
func TestContractSchema(t *testing.T) {
	type object struct {
		Required   []string                   `json:"required"`
		Properties map[string]json.RawMessage `json:"properties"`
		Additional *bool                      `json:"additionalProperties"`
	}
	var schema struct {
		object
		Defs map[string]object `json:"$defs"`
	}
	must(t, json.Unmarshal(read(t, "../../contracts/manifest.schema.json"), &schema))
	for kind, shape := range map[reflect.Type]object{
		reflect.TypeOf(Manifest{}): schema.object,
		reflect.TypeOf(Part{}):     schema.Defs["part"],
		reflect.TypeOf(Total{}):    schema.Defs["total"],
	} {
		if shape.Additional == nil || *shape.Additional || len(shape.Properties) != kind.NumField() {
			t.Fatalf("unexpected properties for %v", kind)
		}
		required := map[string]bool{}
		for _, k := range shape.Required {
			required[k] = true
		}
		for i := 0; i < kind.NumField(); i++ {
			f := kind.Field(i)
			name, opt, _ := strings.Cut(f.Tag.Get("json"), ",")
			if len(shape.Properties[name]) == 0 || required[name] != (opt != "omitempty") {
				t.Errorf("schema drift at %s.%s", kind, name)
			}
		}
	}
}
