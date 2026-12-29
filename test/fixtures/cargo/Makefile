# The button contract for self-test-ci.yml.
.PHONY: lint test e2e

lint:
	@cargo clippy --locked -- -D warnings

test:
	@cargo test --locked
	@echo "fixture test ran"

e2e:
	@cargo run --locked --quiet
	@echo "fixture e2e ran"
