SHELL := /bin/bash

.PHONY: requirements prod-image

run:
	@python3 saskatoon/manage.py runserver

init:
	@python3 -m pip install .['test']
	@saskatoon/fixtures/init
	django-admin compilemessages

migrate:
	@python3 saskatoon/manage.py migrate

migrations:
	@python3 saskatoon/manage.py makemigrations

translations:
	@cd saskatoon && django-admin makemessages --locale fr --domain django

translate:
	django-admin compilemessages

permissions:
	@python3 saskatoon/manage.py check_permissions
	@python3 saskatoon/manage.py export_permissions

collectstatic:
	@python3 saskatoon/manage.py collectstatic

lint:
	@tox -e ruff_format
	@tox -e ruff_imports
	@tox -e djlint_format
	@tox -e css-beautify

staticchecks:
	@tox -e ruff_check
	@tox -e ruff_imports_check
	@tox -e mypy
	@tox -e djlint

unittests:
	@tox -e unittests

baselines:
	@tox -e baselines

requirements:
	@docker run --rm -v "$(CURDIR)":/src -w /src python:3.11-slim-bookworm sh -c '\
		apt-get update -qq && apt-get install -y -qq build-essential pkg-config default-libmysqlclient-dev >/dev/null && \
		pip install -q pip-tools && \
		pip-compile --quiet --extra prod --strip-extras --no-emit-index-url -o requirements/prod.txt setup.py'

prod-image:
	@docker build -f Dockerfile.prod -t saskatoon:prod .
