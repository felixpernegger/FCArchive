#!/bin/sh
# Test fixture: a "sandbox" that sandboxes nothing. The wrapper's preflight must reject it.
while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
shift
exec "$@"
