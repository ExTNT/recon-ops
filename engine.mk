.PHONY: test-contract test-parser test-match test-core
test-contract:
	go test -count=1 ./internal/domain ./internal/reconcile -run 'TestContract|TestAmount'
test-parser:
	go test -count=1 ./internal/reconcile -run 'TestContract|TestSort|TestParser'
test-match:
	go test -count=1 ./internal/reconcile -run 'TestMatch|TestOffset|TestReference'
test-core:
	go test -count=1 -v ./internal/domain ./internal/reconcile ./internal/report ./tests/perf
