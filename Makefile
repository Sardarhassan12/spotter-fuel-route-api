.PHONY: setup data run check lint format typecheck test adversarial audit deploy-check

setup:
	uv sync --all-extras

# One-time data load: schema, Census places, then the OPIS price file.
data:
	uv run python manage.py migrate
	uv run python manage.py load_gazetteer
	uv run python manage.py import_stations

run:
	uv run python manage.py runserver

# Everything CI runs, in the same order.
check: lint typecheck test audit deploy-check

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy .

test:
	uv run pytest --cov

adversarial:
	uv run pytest -m adversarial -q

audit:
	uv run bandit -c pyproject.toml -r engine providers apps common config -ll
	uv run pip-audit

deploy-check:
	DJANGO_SETTINGS_MODULE=config.settings.prod DJANGO_SECRET_KEY=local-deploy-check-$$(date +%s)-0123456789abcdefghij \
	ALLOWED_HOSTS=example.com uv run python manage.py check --deploy --fail-level WARNING
