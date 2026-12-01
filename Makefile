.PHONY: project-setup model-setup test lint explorer explorer-sample

# Set up the project (the analysis notebooks)
project-setup:
	uv sync --all-groups
	uv run pre-commit install

# Add the structure-elucidation model (PyTorch)
model-setup:
	uv sync --all-groups --extra model

# Run tests
test:
	uv run pytest -v

# Run linting
lint:
	uv run ruff check .

# Build the offline explorer (one HTML file, data/output/explorer/) from the tables in data/zenodo/HSQC-Atlas_v1/
explorer:
	uv run hsqc-explorer build

# Build the small explorer (under 1 MB) that is committed to explorer/
explorer-sample:
	uv run hsqc-explorer build --sample 400
