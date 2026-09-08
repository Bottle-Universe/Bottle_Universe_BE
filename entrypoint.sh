#!/bin/sh
set -e

alembic upgrade head
exec uvicorn bottleuniverse.api:app --host 0.0.0.0 --port 8000
