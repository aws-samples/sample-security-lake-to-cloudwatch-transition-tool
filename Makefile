.PHONY: build dev install

build:
	cd sl2cw/web && npm run build
	pip install -e .

dev:
	uvicorn sl2cw.server:app --host 127.0.0.1 --port 3000 --reload

install:
	pip install -e .[dev]
