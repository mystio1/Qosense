#!/usr/bin/env bash
# Build and load the CAKE queue module (sch_cake) for the WSL2 kernel.
#
# Only needed on Windows Subsystem for Linux: Microsoft's kernel is built
# without CAKE. An ordinary Ubuntu host or VM already ships it, so there,
# "sudo modprobe sch_cake" is all that is needed.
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
module="${work}/sch_cake-${release}.ko"

load() {
  if lsmod | grep -q '^sch_cake '; then
    echo "sch_cake is already loaded."
  else
    insmod "${module}"
    echo "sch_cake loaded into ${release}."
  fi
}

if [[ "${1:-}" == "--load" ]]; then
  load
  exit 0
fi

if [[ "${release}" != *microsoft* ]]; then
  echo "This is not a WSL kernel (${release}). Use: sudo modprobe sch_cake" >&2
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
scripts/config --module CONFIG_NET_SCH_CAKE
make olddefconfig >/dev/null

# An empty LOCALVERSION stops the build adding "+" for a git tree, so the
# release string matches the running kernel exactly.
built="$(make -s LOCALVERSION= kernelrelease)"
if [[ "${built}" != "${release}" ]]; then
  echo "Source builds ${built}, but the running kernel is ${release}." >&2
  exit 1
fi

# The whole tree is built so Module.symvers holds the running kernel's symbol
# versions (the kernel is built with CONFIG_MODVERSIONS). Low priority keeps
# the machine usable meanwhile.
nice -n 19 make -j"$(nproc)" LOCALVERSION= >"${work}/build.log" 2>&1
cp net/sched/sch_cake.ko "${module}"
modinfo "${module}" | grep -E '^(vermagic|filename)'
load
