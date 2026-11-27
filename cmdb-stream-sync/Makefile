export PYTHONPATH := src
demo:
	python3 -m cmdbsync demo
test:
	python3 -m unittest discover -s tests -v
verify-audit:
	python3 -m cmdbsync verify-audit out/audit.jsonl
