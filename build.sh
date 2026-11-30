#!/usr/bin/env bash
# Build step for Render / Railway. Demo data is loaded separately and explicitly.
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
