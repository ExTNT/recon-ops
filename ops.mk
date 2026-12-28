PROFILE ?= compact
VERSION ?= 1.0.0-rc.2
ARCH ?= amd64
.PHONY: doctor test-deploy test-entry test-alerts test-backup test-ops build-release verify-offline drill-restore shadow-check shadow-verify drill-cutover handover-check
doctor:
	@ops/preflight.sh
test-deploy:
	@ops/tests/deploy.sh
test-entry: test-entry-local
	@ops/entry-check.sh
.PHONY: test-entry-local
test-entry-local:
	@ops/tests/entry.sh
test-alerts:
	@ops/tests/watchdog.sh
test-backup:
	@ops/tests/backup.sh
	@ops/tests/recovery-secrets.sh
test-ops: test-deploy test-entry-local test-alerts test-backup
	@python3 -B ops/tests/contracts.py
	@for f in ops/*.sh ops/tests/*.sh deploy/images/*.sh; do bash -n "$$f" || exit; done
	@shellcheck -x -P ops ops/*.sh ops/tests/*.sh deploy/images/*.sh
build-release:
	@ops/build-release.sh "$(VERSION)" "$(ARCH)"
verify-offline:
	@ops/verify-offline.sh "$(PROFILE)"
drill-restore:
	@ops/drill.sh restore
shadow-check:
	@ops/shadow.sh
shadow-verify:
	@ops/compare-shadow.sh
drill-cutover:
	@ops/drill.sh cutover
.PHONY: change-window
change-window:
	@python3 -IB ops/change.py --window
handover-check:
	@ops/handover.sh
.PHONY: handover-local handover-info
handover-info: export RECON_HANDOVER_POINT := $(RECON_HANDOVER_POINT)
handover-info:
	@ops/handover.sh --info
handover-local:
	@ops/handover.sh --local

.PHONY: test-images
test-images:
	@ops/tests/images.sh "$(VERSION)"
.PHONY: maven-cache
maven-cache:
	@ops/maven-cache.sh
.PHONY: test-monitoring
test-monitoring:
	@RECON_TEST_MONITORING=1 ops/tests/images.sh "$(VERSION)"

.PHONY: test-rebuild
test-rebuild:
	@ops/test-db.sh rebuild
