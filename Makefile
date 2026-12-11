.PHONY: install lint typecheck test eval playground run-server tf-validate clean

install:
	uv sync --dev

lint:
	uv run ruff check app tests
	uv run ruff format --check app tests

typecheck:
	uv run mypy app

test:
	uv run pytest tests/unit tests/eval/test_golden_regression.py -v

test-stdlib:
	python3 -m unittest discover -s tests/unit -p "test_*.py" -v

eval:
	uv run adk eval app tests/eval/evalsets/birthday_gift_concierge.evalset.json \
		--config_file_path tests/eval/eval_config.json \
		--print_detailed_results

playground:
	uv run adk web .

run-server:
	uv run uvicorn app.server:fastapi_app --host 0.0.0.0 --port 8080

tf-validate:
	terraform -chdir=deployment/terraform init -backend=false
	terraform -chdir=deployment/terraform fmt -check -recursive
	terraform -chdir=deployment/terraform validate

deploy-cloud-run:
	@echo "Deploy via Terraform or agents-cli:"
	@echo "  agents-cli deploy --project $$GOOGLE_CLOUD_PROJECT --region us-central1"

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache data/runtime
