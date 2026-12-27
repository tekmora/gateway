-include .config/praetor/engine.mk
PRAETORCTL ?= praetorctl
.PHONY: verify-all
verify-all:
	@$(PRAETORCTL) compile-context --verify
	@$(PRAETORCTL) caveman check --configured-sources
	@$(PRAETORCTL) audit
	@test -z "$$(gofmt -l tools/cordana-litellmctl/*.go)"
	go -C tools/cordana-litellmctl vet ./...
	go -C tools/cordana-litellmctl test -race -count=1 ./...
	python3 -m unittest discover -s apps/ai/litellm/tests -p 'test_*.py'
