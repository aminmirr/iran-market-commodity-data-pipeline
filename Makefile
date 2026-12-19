.PHONY: setup sample collect warehouse dbt analysis test all clean

setup:      ## install every dependency into .venv
	uv sync --all-extras

sample:     ## synthetic database, no network needed
	uv run python scripts/make_sample_db.py

collect:    ## real data (TGJU and TSETMC need an Iranian IP)
	uv run python -m collectors.run_all

warehouse:  ## SQLite -> DuckDB raw schema
	uv run python -m pipeline.load_warehouse

dbt:        ## build and test every dbt model
	cd dbt && uv run dbt build --profiles-dir .

analysis:   ## metrics report in reports/<today>/
	uv run python -m analysis.run

test:
	uv run pytest -q

all: sample warehouse dbt test

clean:
	rm -rf data/warehouse.duckdb dbt/target reports
