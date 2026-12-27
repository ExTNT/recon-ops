# The offline local build is an engineering check. The release build requires Maven.
NODE_BIN ?= $(if $(wildcard /usr/bin/node),/usr/bin/node,node)
.PHONY: test-portal test-portal-local test-portal-js test-e2e
test-portal-js:
	@command -v $(NODE_BIN) >/dev/null || { echo 'BLOCKED: 需要 Node.js 20+'; exit 2; }
	$(NODE_BIN) --check portal/src/main/webapp/assets/portal.js
	$(NODE_BIN) portal/src/test/model.test.mjs
	python3 -m py_compile tests/e2e/*.py
	python3 -m unittest discover -s tests/e2e -v
test-portal: test-portal-js
	@command -v mvn >/dev/null || { echo 'BLOCKED: 缺少 Maven，需 JDK 17 + Maven 3.9 与依赖缓存'; exit 2; }
	mvn -f portal/pom.xml verify
test-portal-local: test-portal-js
	bash portal/build-local.sh
test-e2e:
	python3 tests/e2e/portal.py

.PHONY: test-stack
test-stack: build test-portal
	bash ops/tests/stack.sh
