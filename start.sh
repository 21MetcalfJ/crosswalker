#!/usr/bin/env sh
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python -m crosswalker "$@"
fi
echo "Crosswalker is not set up yet: run  sh setup.sh  first."
exit 1
