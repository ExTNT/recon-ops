package reconcile

type Summary struct {
	Result      string `json:"result"`
	CountA      int64  `json:"count_a"`
	CountB      int64  `json:"count_b"`
	Matched     int64  `json:"matched"`
	Different   int64  `json:"different"`
	OnlyA       int64  `json:"only_a"`
	OnlyB       int64  `json:"only_b"`
	TotalAMinor string `json:"total_a_minor,omitempty"`
	TotalBMinor string `json:"total_b_minor,omitempty"`
	Conserved   bool   `json:"conserved"`
}

func (s Summary) validCounts() bool {
	return s.CountA == s.Matched+s.Different+s.OnlyA && s.CountB == s.Matched+s.Different+s.OnlyB
}

type Request struct {
	ScopeID, BusinessDate, DirA, DirB, DigestA, DigestB string
}

// Sink receives uncommitted rows. The caller must isolate them until Run
// succeeds and returns Conserved=true.
type Sink struct {
	Difference func(Difference) error
	Control    func(Control) error
}
