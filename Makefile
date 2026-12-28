SHELL := /bin/bash
.DEFAULT_GOAL := help
VERSION ?= 1.0.0-rc.3
ARCH ?= amd64
PROFILE ?= compact
export GOCACHE ?= $(CURDIR)/.local/go-cache
export GOPATH ?= $(CURDIR)/.local/go
export GOTOOLCHAIN ?= local
export VERSION PROFILE ARCH
-include ops.mk engine.mk portal.mk
.PHONY: help verify build test-config test-storage test-calendar test-db test-ingest test-scan test-lease test-publish test-cases test-delivery test-api test-auth test-fault acceptance acceptance-report qualify source-package
help:
	@cat docs/commands.md
.PHONY: check-plan
check-plan:
	@python3 -B ops/tests/plan.py
build:
	@mkdir -p bin
	CGO_ENABLED=0 go build -buildvcs=false -trimpath -ldflags "-X main.version=$(VERSION)" -o bin/recon ./cmd/recon
test-config test-storage test-calendar:
	go test -count=1 ./internal/$(@:test-%=%)
.PHONY: test-publish-crash
test-publish-crash:
	@for program in initdb pg_ctl postgres psql go; do command -v "$$program" >/dev/null || { echo "BLOCKED missing $$program"; exit 3; }; done
	@[[ "$$(postgres --version)" == *" 16."* && $$EUID != 0 ]] || { echo "BLOCKED PostgreSQL 16 and non-root required"; exit 3; }
	RECON_CRASH_CLUSTER=1 go test -mod=vendor -timeout=4m -count=1 -v -run '^TestPublicationCrash$$' ./tests/integration
.PHONY: test-worker-pause
test-worker-pause:
	@bash ops/test-db.sh worker-pause
test-lease: test-worker-pause
test-fault: test-sql test-download test-space test-publish-crash test-worker-pause test-db
	@bash ops/test-db.sh upgrade
	go test -count=1 -v ./tests/fault
test-ingest: test-storage test-db
	go test -count=1 -v ./internal/ingest
test-scan: test-calendar
test-api: test-auth
	python3 -B contracts/openapi.py --check
	go test -count=1 ./tests/contract
# Each of these targets requires the same multi-client integration suite.
# Let Make run it once per invocation, including grouped acceptance runs.
test-scan test-lease test-publish test-cases test-delivery test-auth: test-db
test-db:
	@bash ops/test-db.sh db
verify: verify-local test-db test-rebuild test-portal
.PHONY: verify-local
verify-local: check-dictionary test-config test-storage test-calendar test-contract test-core test-sql test-standalone test-ops test-portal-js test-delivery-package
	python3 -m unittest discover -s tests/acceptance -v
	python3 -B -m unittest discover -s tests/lab -v
	shellcheck -x tests/lab/*.sh
	go test -race ./...
	go vet ./...
	@for f in ops/*.sh; do bash -n "$$f" && shellcheck -x -P ops "$$f" || exit 1; done
	@if git rev-parse --git-dir >/dev/null 2>&1; then git diff --check; else echo 'Git 工作树不可用，跳过差异检查'; fi
acceptance: export CASE := $(CASE)
acceptance:
	@python3 ops/acceptance.py "$$CASE"
.PHONY: acceptance-auto acceptance-stack
acceptance-auto:
	@python3 -uB ops/acceptance.py auto
acceptance-stack:
	@RECON_LOCAL_TECHNICAL=1 python3 -uB ops/acceptance.py stack
acceptance-report:
	@python3 ops/acceptance.py report
.PHONY: acceptance-form acceptance-import
acceptance-form acceptance-import: export RECON_REVIEW_DIR := $(RECON_REVIEW_DIR)
acceptance-form acceptance-import: export RELEASE_DIR := $(RELEASE_DIR)
acceptance-form acceptance-import: export CASE := $(CASE)
acceptance-form acceptance-import:
	@python3 -B ops/acceptance_review.py "$@"
.PHONY: evidence-package verify-evidence
verify-evidence: export EVIDENCE_PACKAGE := $(EVIDENCE_PACKAGE)
evidence-package verify-evidence:
	@python3 -B ops/evidence_bundle.py "$@" "$(VERSION)" "$(RELEASE_DIR)"
.PHONY: delivery-package verify-delivery test-delivery-package
delivery-package verify-delivery: export EVIDENCE_PACKAGE := $(EVIDENCE_PACKAGE)
delivery-package verify-delivery: export DELIVERY_DIR := $(DELIVERY_DIR)
delivery-package verify-delivery: export DELIVERY_TMP := $(DELIVERY_TMP)
delivery-package verify-delivery: export ROLLBACK_VERSION := $(ROLLBACK_VERSION)
delivery-package verify-delivery:
	@python3 -B ops/delivery.py "$@" "$$VERSION" "$$ROLLBACK_VERSION"
test-delivery-package:
	@python3 -B -m unittest -v ops.tests.test_delivery ops.tests.test_source_tree
source-package:
	bash ops/source-package.sh
qualify:
	bash ops/qualify.sh

.PHONY: review-qualification
review-qualification: export QUALIFY_DIR := $(QUALIFY_DIR)
review-qualification: export RELEASE_DIR = $(if $(wildcard ./CHECKSUMS),.,dist/recon-ops-$(VERSION)-linux-$(ARCH))
review-qualification:
	@python3 -B ops/qualification_review.py "$$QUALIFY_DIR" "$$RELEASE_DIR"

.PHONY: test-sql
test-sql:
	bash ops/test-db.sh sql

.PHONY: test-standalone
test-standalone:
	bash ops/test-db.sh standalone

.PHONY: verify-components
verify-components:
	bash ops/verify-components.sh

.PHONY: dictionary check-dictionary test-load test-published test-published-small
dictionary check-dictionary:
	bash ops/test-db.sh $@
test-load test-published test-published-small: build test-portal
	CGO_ENABLED=0 go build -mod=vendor -buildvcs=false -trimpath -o bin/recon-load ./tests/perf
	bash ops/tests/stack.sh $(@:test-%=%)

RELEASE_DIR ?= dist/recon-ops-$(VERSION)-linux-$(ARCH)
.PHONY: reproduce
reproduce:
	@bash ops/reproduce.sh "$(RELEASE_DIR)"

.PHONY: test-shadow
test-shadow:
	@bash ops/test-db.sh shadow
.PHONY: test-enrollment
test-enrollment:
	@bash ops/test-db.sh enrollment

.PHONY: test-lab test-lab-media test-lab-reboot test-lab-rebuild test-lab-upgrade test-lab-migrate
RECON_LAB_PREVIOUS ?=
RECON_LAB_SCRATCH ?= $(HOME)
RECON_LAB_RELEASE ?= $(CURDIR)/dist/recon-ops-$(VERSION)-linux-amd64
test-lab test-lab-media test-lab-reboot test-lab-rebuild test-lab-upgrade test-lab-migrate:
	@python3 -B ops/lab_record.py "$(VERSION)" "$(RECON_LAB_BASE)" "$(RECON_LAB_RELEASE)" "$(RECON_LAB_SCRATCH)" "$@" "$(PROFILE)" "$(RECON_LAB_PREVIOUS)"

.PHONY: test-history
test-history:
	@bash ops/test-db.sh history

.PHONY: test-alert-events
test-alert-events:
	@bash ops/test-db.sh alert-events

.PHONY: test-control-review
test-control-review:
	@bash ops/test-db.sh control-review

.PHONY: test-batch-trace
test-batch-trace:
	@bash ops/test-db.sh batch-trace

.PHONY: test-forecast
test-forecast:
	go test -count=1 -v ./internal/schedule
	@bash ops/test-db.sh forecast

.PHONY: test-input-progress
test-input-progress:
	@bash ops/test-db.sh input-progress

.PHONY: test-release-check test-release-load
test-release-check test-release-load:
	@python3 -uB tests/bench/release_load.py launch $@ "$(RELEASE_DIR)"

.PHONY: test-k3s-check test-k3s-load
test-k3s-check test-k3s-load:
	@python3 -uB tests/bench/native_cluster.py $@ "$(RELEASE_DIR)"

.PHONY: test-activation test-calendar-revision test-input-versions test-file-point test-download
test-activation test-calendar-revision test-input-versions test-file-point test-download:
	@bash ops/test-db.sh $(@:test-%=%)

.PHONY: test-space
test-space:
	shellcheck tests/fault/space.sh
	@bash ops/test-db.sh space-bytes
	@bash ops/test-db.sh space-inodes
