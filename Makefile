.PHONY: setup run test lint format typecheck audit

setup:
	uv sync --all-extras

run:
	uv run python manage.py runserver

test:
	uv run pytest --cov

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy .

audit:
	uv run bandit -c pyproject.toml -r engine providers apps common config -ll
	uv run pip-audit
