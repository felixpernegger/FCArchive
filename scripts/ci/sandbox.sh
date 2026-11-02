#!/usr/bin/env bash
# OS-level sandbox prerequisites, checked before anything is set up. Fails closed.
# The full live probe (write outside the allowed path must fail, sockets blocked) runs later as
# `scripts/comparator --preflight`, once the tools exist.
#
# Backend "standalone" (Lean < 4.35): Landlock ABI >= 3 and systemd-run. In CI (COMPARATOR_SYSTEMD=system)
# also passwordless sudo, since runners have no user systemd manager.
# Backend "lake" (Lean >= 4.35, later): bubblewrap with unprivileged user namespaces; on Ubuntu 24.04
# that needs kernel.apparmor_restrict_unprivileged_userns=0 (ephemeral runners only) or an AppArmor profile.
set -euo pipefail
CODE=$(cd "$(dirname "$0")/../.." && pwd)
backend=$(python3 -I -c 'import re,sys; print(re.search(r"^BACKEND = \"(\w+)\"", open(sys.argv[1]).read(), re.M).group(1))' "$CODE/scripts/comparator")
echo "kernel $(uname -r), backend $backend, systemd mode ${COMPARATOR_SYSTEMD:-user}"
case "$backend" in
standalone)
  abi=$(python3 -I -c 'import ctypes; l=ctypes.CDLL(None, use_errno=True); print(l.syscall(444, None, ctypes.c_size_t(0), ctypes.c_uint32(1)))')
  echo "Landlock ABI: $abi"
  [ "$abi" -ge 3 ] || { echo "Landlock ABI >= 3 required" >&2; exit 1; }
  command -v systemd-run >/dev/null || { echo "systemd-run missing" >&2; exit 1; }
  if [ "${COMPARATOR_SYSTEMD:-user}" = system ]; then
    sudo -n true || { echo "COMPARATOR_SYSTEMD=system needs passwordless sudo" >&2; exit 1; }
    sudo -n systemd-run --wait --pipe --quiet --collect --uid="$(id -u)" \
      --property=PrivateNetwork=yes --property=RestrictAddressFamilies='~AF_UNIX AF_INET AF_INET6' \
      -- /bin/true || { echo "systemd-run with the sandbox properties failed" >&2; exit 1; }
  fi
  ;;
lake)
  sudo apt-get install -y --no-install-recommends bubblewrap
  if [ "$(sysctl -n kernel.apparmor_restrict_unprivileged_userns 2>/dev/null || echo 0)" = 1 ]; then
    [ -n "${CI:-}" ] || { echo "refusing to change the userns sysctl outside CI" >&2; exit 1; }
    sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0
  fi
  bwrap --ro-bind / / --dev /dev --proc /proc --unshare-all --die-with-parent true \
    || { echo "bubblewrap cannot create a sandbox" >&2; exit 1; }
  ;;
*) echo "unknown backend $backend" >&2; exit 1 ;;
esac
echo "sandbox prerequisites ok"
