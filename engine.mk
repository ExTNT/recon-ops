.PHONY: test-contract test-parser test-match test-core test-reference
test-contract:
	go test -count=1 ./internal/domain ./internal/reconcile -run 'TestContract|TestAmount'
test-parser:
	go test -count=1 ./internal/reconcile -run 'TestContract|TestSort|TestParser'
test-match:
	go test -count=1 ./internal/reconcile -run 'TestMatch|TestOffset|TestReference'
test-reference:
	@set -euo pipefail; tmp=$$(mktemp -d); trap 'rm -rf -- "$$tmp"' EXIT; \
	  CGO_ENABLED=0 go build -mod=vendor -buildvcs=false -trimpath -ldflags "-X main.version=$(VERSION)" -o "$$tmp/recon" ./cmd/recon; \
	  python3 -IB tests/standalone/keys.py "$$tmp/recon"
test-core: test-reference
	go test -count=1 -v ./internal/domain ./internal/reconcile ./internal/report ./tests/perf
