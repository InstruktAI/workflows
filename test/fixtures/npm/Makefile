# The button contract for self-test-ci.yml.
.PHONY: lint test e2e

lint:
	@npm ls --all

test:
	@node -e "require('ms')"
	@echo "fixture test ran"

e2e:
	@node -e "process.exit(require('ms')('1s') === 1000 ? 0 : 1)"
	@echo "fixture e2e ran"
