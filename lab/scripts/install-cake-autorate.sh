#!/usr/bin/env bash
# Install cake-autorate for the adaptive CAKE comparison baseline.
#
# cake-autorate (https://github.com/lynxthecat/cake-autorate) is GPL-2.0 and
# is NOT part of this repository. This script downloads one pinned release
# onto the laboratory host, outside the repository, owned by root so the
# laboratory agent will agree to run it (agent/autorate.py checks this).
#
# The kernel must also provide the CAKE queue (sch_cake). Check with:
#     sudo modprobe sch_cake && echo available
set -euo pipefail

VERSION="${CAKE_AUTORATE_VERSION:-v3.2.2}"
DEST="${QOSENSE_CAKE_AUTORATE_DIR:-/opt/cake-autorate}"
URL="https://github.com/lynxthecat/cake-autorate/archive/refs/tags/${VERSION}.tar.gz"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo: the installed files must be owned by root." >&2
  exit 1
fi

# fping is cake-autorate's default pinger; jq and the rest are what it uses.
apt-get install -y -q fping jq curl tar >/dev/null

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
curl -fsSL "${URL}" -o "${work}/cake-autorate.tar.gz"
tar -xzf "${work}/cake-autorate.tar.gz" -C "${work}"
source_dir="$(find "${work}" -maxdepth 1 -type d -name 'cake-autorate-*' | head -n 1)"

for file in cake-autorate.sh defaults.sh lib.sh; do
  if [[ ! -f "${source_dir}/${file}" ]]; then
    echo "Release ${VERSION} has no ${file}; the agent expects it." >&2
    exit 1
  fi
done

install -d -o root -g root -m 0755 "${DEST}"
install -o root -g root -m 0755 "${source_dir}/cake-autorate.sh" "${DEST}/cake-autorate.sh"
install -o root -g root -m 0644 "${source_dir}/defaults.sh" "${DEST}/defaults.sh"
install -o root -g root -m 0644 "${source_dir}/lib.sh" "${DEST}/lib.sh"
install -o root -g root -m 0644 "${source_dir}/LICENCE.md" "${DEST}/LICENCE.md" 2>/dev/null || true
echo "${VERSION}" > "${DEST}/VERSION"

# The agent writes these settings (agent/autorate.py). Stop here if this
# release does not know one of them, rather than run with a silent default.
for name in dl_if ul_if min_dl_shaper_rate_kbps base_dl_shaper_rate_kbps \
  max_dl_shaper_rate_kbps reflectors no_pingers randomize_reflectors pinger_binary \
  log_file_path_override output_cake_changes; do
  if ! grep -q "^${name}=" "${DEST}/defaults.sh"; then
    echo "cake-autorate ${VERSION} has no setting '${name}'; update agent/autorate.py." >&2
    exit 1
  fi
done

echo "cake-autorate ${VERSION} installed in ${DEST}"
