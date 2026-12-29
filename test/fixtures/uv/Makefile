# The button contract for self-test-ci.yml.
.PHONY: install lint test e2e

install:
	@uv sync --locked

lint:
	@uv lock --check

test:
	@uv run --locked python -c "import idna, six"
	@echo "fixture test ran"

e2e:
	@uv run --locked --no-dev python -c "import six"
	@echo "fixture e2e ran"
