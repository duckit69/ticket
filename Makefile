.PHONY: test lint format check run

test:
	python manage.py compilemessages --settings config.settings_test > /dev/null
	pytest --cov

lint:
	ruff check .
	ruff format --check .

format:
	ruff check --fix .
	ruff format .

check:
	python manage.py makemigrations --check --dry-run --settings config.settings_test
	DJANGO_SECRET_KEY=local-check-deploy-key-long-enough-for-the-check-0123456789 \
	DJANGO_ALLOWED_HOSTS=tickets.example.com DJANGO_HSTS_SECONDS=31536000 \
	python manage.py check --deploy --fail-level WARNING

run:
	DJANGO_DEBUG=1 python manage.py runserver
