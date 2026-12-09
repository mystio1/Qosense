#!/usr/bin/env bash
# Build and load the two traffic-control modules the WSL2 kernel lacks:
#
#   sch_cake      the CAKE queue (the CAKE baselines)
#   act_connmark  copies a connection's mark onto inbound packets before they
#                 are shaped (the optional router-style marking, --marking)
#
# Only needed on Windows Subsystem for Linux: Microsoft's kernel is built
# without them. An ordinary Ubuntu host or VM already ships both, so there,
# "sudo modprobe sch_cake act_connmark" is all that is needed.
#
# This compiles Microsoft's published source for the running kernel version
# with the running kernel's own configuration plus CAKE as a module, so the
# module's symbol versions match the running kernel. It takes about half an
# hour on a laptop and several gigabytes of disk. It does not replace the
# kernel; the module is loaded into the running one with insmod.
#
#     sudo bash scripts/build-cake-module-wsl.sh            # build and load
#     sudo bash scripts/build-cake-module-wsl.sh --load     # load a built module
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo." >&2
  exit 1
fi

release="$(uname -r)"                       # e.g. 6.6.87.2-microsoft-standard-WSL2
version="${release%%-*}"                    # e.g. 6.6.87.2
work="${QOSENSE_KERNEL_WORK:-/root/cake}"
source_dir="${work}/kernel"
modules=(sch_cake act_connmark)

load() {
  for name in "${modules[@]}"; do
    if lsmod | grep -q "^${name} "; then
      echo "${name} is already loaded."
    elif [[ -f "${work}/${name}-${release}.ko" ]]; then
      insmod "${work}/${name}-${release}.ko"
      echo "${name} loaded into ${release}."
    else
      echo "${name} is not built yet: run this script without --load." >&2
    fi
  done
}

if [[ "${1:-}" == "--load" ]]; then
  load
  exit 0
fi

if [[ "${release}" != *microsoft* ]]; then
  echo "This is not a WSL kernel (${release}). Use: sudo modprobe sch_cake act_connmark" >&2
  exit 1
fi

apt-get install -y -q build-essential flex bison libelf-dev libssl-dev dwarves bc cpio git \
  >/dev/null

mkdir -p "${work}"
if [[ ! -d "${source_dir}" ]]; then
  git clone --depth 1 --branch "linux-msft-wsl-${version}" \
    https://github.com/microsoft/WSL2-Linux-Kernel.git "${source_dir}"
fi
cd "${source_dir}"

zcat /proc/config.gz > .config
scripts/config --module CONFIG_NET_SCH_CAKE --module CONFIG_NET_ACT_CONNMARK
make olddefconfig >/dev/null

# An empty LOCALVERSION stops the build adding "+" for a git tree, so the
# release string matches the running kernel exactly.
built="$(make -s LOCALVERSION= kernelrelease)"
if [[ "${built}" != "${release}" ]]; then
  echo "Source builds ${built}, but the running kernel is ${release}." >&2
  exit 1
fi

# The whole tree is built once so Module.symvers holds the running kernel's
# symbol versions (the kernel is built with CONFIG_MODVERSIONS); after that,
# only the traffic-control directory is rebuilt. Low priority keeps the
# machine usable meanwhile.
if [[ -f Module.symvers ]]; then
  nice -n 19 make LOCALVERSION= modules_prepare >"${work}/build.log" 2>&1
  nice -n 19 make -j"$(nproc)" LOCALVERSION= M=net/sched modules >>"${work}/build.log" 2>&1
else
  nice -n 19 make -j"$(nproc)" LOCALVERSION= >"${work}/build.log" 2>&1
fi
for name in "${modules[@]}"; do
  cp "net/sched/${name}.ko" "${work}/${name}-${release}.ko"
  modinfo "${work}/${name}-${release}.ko" | grep -E '^(vermagic|filename)'
done
load
