#!/usr/bin/env bash
set -euo pipefail

# Build script Rozen Kernel (NadekoSU + SUSFS, TCP CUBIC, zRAM LZ4, MTK HWFBE, opsional Tune-able 2.6 GHz OC)
# untuk Redmi 10A (dandelion / dandelion_c3l2 / blossom)
#
# Penggunaan:
#   ./build_redmi10a.sh                   # Build Rozen + NadekoSU + SUSFS (non-OC)
#   ./build_redmi10a.sh --oc              # Build Rozen + NadekoSU + SUSFS + Safe Tune-able 2.6 GHz OC
#   ./build_redmi10a.sh --no-susfs --oc   # Build Rozen + NadekoSU + Safe Tune-able 2.6 GHz OC (tanpa SUSFS)
#   ./build_redmi10a.sh --pull [--oc]     # Reset patch lokal, git pull, lalu build

SUSFS=true
OC=false
DO_PULL=false

for arg in "$@"; do
    case "$arg" in
        --no-susfs) SUSFS=false ;;
        --susfs)    SUSFS=true ;;
        --oc)       OC=true ;;
        --no-oc)    OC=false ;;
        --pull)     DO_PULL=true ;;
        -h|--help)
            echo "Penggunaan: $0 [--susfs|--no-susfs] [--oc|--no-oc] [--pull]"
            exit 0
            ;;
        *)
            echo "Argumen tidak dikenal: $arg"
            echo "Penggunaan: $0 [--susfs|--no-susfs] [--oc|--no-oc] [--pull]"
            exit 1
            ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "${SCRIPT_DIR}/Makefile" ] && [ -f "${SCRIPT_DIR}/arch/arm64/configs/blossom_defconfig" ]; then
    KERNEL_DIR="${SCRIPT_DIR}"
    ROOT_DIR="$(dirname "${SCRIPT_DIR}")"
else
    ROOT_DIR="${SCRIPT_DIR}"
    KERNEL_DIR="${ROOT_DIR}/Nadeko-kernel"
fi

AK3_DIR="${ROOT_DIR}/AnyKernel3"
TC_DIR="${ROOT_DIR}/toolchains"
OUT_DIR="${KERNEL_DIR}/out"
JOBS="$(nproc)"

CPUFREQ_MAIN="drivers/misc/mediatek/base/power/cpufreq_v1/src/mtk_cpufreq_main.c"
CPUFREQ_PV="drivers/misc/mediatek/base/power/cpufreq_v1/src/mach/mt6765/mtk_cpufreq_opp_pv_table.h"
CPUFREQ_OPP="drivers/misc/mediatek/base/power/cpufreq_v1/src/mach/mt6765/mtk_cpufreq_opp_table.h"

export ARCH=arm64
export SUBARCH=arm64
export KBUILD_BUILD_USER="rozen"
export KBUILD_BUILD_HOST="redmi10a"

if [ "${DO_PULL}" = "true" ]; then
    echo "==> [0/6] Reset patch sementara & git pull latest main..."
    cd "${KERNEL_DIR}"
    git checkout -- .
    rm -f fs/susfs.c include/linux/susfs.h include/linux/susfs_def.h
    rm -rf susfs-rejects
    git pull --ff-only
fi

echo "==> [1/6] Menyiapkan toolchain (crdroid Clang + LineageOS GCC 4.9)..."
mkdir -p "${TC_DIR}"
if [ ! -d "${TC_DIR}/clang" ]; then
    git clone --depth=1 https://gitlab.com/crdroidandroid/android_prebuilts_clang_host_linux-x86_clang-r428724.git "${TC_DIR}/clang"
fi
if [ ! -d "${TC_DIR}/gcc-aarch64" ]; then
    GIT_SSL_NO_VERIFY=1 git clone --depth=1 https://github.com/LineageOS/android_prebuilts_gcc_linux-x86_aarch64_aarch64-linux-android-4.9.git "${TC_DIR}/gcc-aarch64"
fi
if [ ! -d "${TC_DIR}/gcc-arm" ]; then
    GIT_SSL_NO_VERIFY=1 git clone --depth=1 https://github.com/LineageOS/android_prebuilts_gcc_linux-x86_arm_arm-linux-androideabi-4.9.git "${TC_DIR}/gcc-arm"
fi

if [ ! -d "${AK3_DIR}" ]; then
    echo "==> Menyiapkan AnyKernel3..."
    git clone -b nadeko --depth=1 https://github.com/dre698/AnyKernel3.git "${AK3_DIR}"
fi

export PATH="${TC_DIR}/clang/bin:${TC_DIR}/gcc-aarch64/bin:${TC_DIR}/gcc-arm/bin:${PATH}"

echo "==> [2/6] Integrasi NadekoSU (kernel-level root)..."
cd "${KERNEL_DIR}"
if [ ! -d "${KERNEL_DIR}/KernelSU/kernel" ] || \
   [ ! -e "${KERNEL_DIR}/drivers/kernelsu" ] || \
   ! grep -q "kernelsu" "${KERNEL_DIR}/drivers/Kconfig" || \
   ! grep -q "kernelsu" "${KERNEL_DIR}/drivers/Makefile"; then
    echo "    Memasang / menyambungkan ulang NadekoSU ke drivers/Kconfig & drivers/Makefile..."
    rm -rf KernelSU drivers/kernelsu
    curl -LSs "https://raw.githubusercontent.com/dre698/NadekoSU/main/kernel/setup.sh" | bash
else
    echo "    NadekoSU sudah terpasang & tersambung, lanjut..."
fi

if [ "${SUSFS}" = "true" ]; then
    echo "==> [3/6] Integrasi SUSFS (hide root level kernel)..."
    if [ ! -f "${KERNEL_DIR}/include/linux/susfs.h" ]; then
        chmod +x .github/scripts/susfs_setup.sh
        .github/scripts/susfs_setup.sh
    else
        echo "    SUSFS patch sudah terpasang di working tree, lanjut..."
    fi
else
    echo "==> [3/6] Melewati SUSFS (--no-susfs)..."
    if [ -f "${KERNEL_DIR}/include/linux/susfs.h" ]; then
        echo "    Membersihkan patch SUSFS sebelumnya..."
        git checkout -- .
        rm -f fs/susfs.c include/linux/susfs.h include/linux/susfs_def.h
    fi
fi

if [ "${OC}" = "true" ]; then
    echo "==> [3b/6] Menerapkan Rozen Safe Tune-able 2.6 GHz OC patch..."
    if ! grep -q "rozen_oc_cap_khz" "${CPUFREQ_MAIN}"; then
        python3 .github/scripts/oc_patch.py
    else
        echo "    OC patch sudah terpasang di working tree, lanjut..."
    fi
else
    if grep -q "rozen_oc_cap_khz" "${CPUFREQ_MAIN}"; then
        echo "==> [3b/6] Membersihkan OC patch sebelumnya (--no-oc)..."
        git checkout -- "${CPUFREQ_MAIN}" "${CPUFREQ_PV}" "${CPUFREQ_OPP}"
    fi
fi

echo "==> [4/6] Konfigurasi blossom_defconfig (Rozen + TCP CUBIC + zRAM LZ4)..."
MAKE_ARGS=(
    O=out
    ARCH=arm64
    CC=clang
    CLANG_TRIPLE=aarch64-linux-gnu-
    CROSS_COMPILE=aarch64-linux-android-
    CROSS_COMPILE_ARM32=arm-linux-androideabi-
)
make "${MAKE_ARGS[@]}" blossom_defconfig

LOCALVER="-Rozen"
[ "${SUSFS}" = "true" ] && LOCALVER="${LOCALVER}-SUSFS"
[ "${OC}" = "true" ] && LOCALVER="${LOCALVER}-OC"

if [ "${SUSFS}" = "true" ]; then
    scripts/config --file "${OUT_DIR}/.config" \
        --disable KSU_MANUAL_HOOK \
        --disable KSU_TRACEPOINT_HOOK \
        --enable KSU_SUSFS \
        --enable KSU_SUSFS_SUS_PATH \
        --enable KSU_SUSFS_SUS_MOUNT \
        --enable KSU_SUSFS_SUS_KSTAT \
        --enable KSU_SUSFS_SPOOF_UNAME \
        --enable KSU_SUSFS_ENABLE_LOG \
        --enable KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS \
        --enable KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG \
        --enable KSU_SUSFS_OPEN_REDIRECT \
        --enable KSU_SUSFS_SUS_MAP
fi

scripts/config --file "${OUT_DIR}/.config" --set-str LOCALVERSION "${LOCALVER}"
make "${MAKE_ARGS[@]}" olddefconfig

# Verifikasi wajib agar tidak mungkin build jadi tanpa KSU/SUSFS
if ! grep -q "^CONFIG_KSU=y" "${OUT_DIR}/.config"; then
    echo "ERROR: CONFIG_KSU=y tidak aktif di out/.config! Build dibatalkan."
    exit 1
fi
if [ "${SUSFS}" = "true" ] && ! grep -q "^CONFIG_KSU_SUSFS=y" "${OUT_DIR}/.config"; then
    echo "ERROR: CONFIG_KSU_SUSFS=y tidak aktif di out/.config! Build dibatalkan."
    exit 1
fi
echo "    Verifikasi .config OK: $(grep -E '^CONFIG_KSU(=|_SUSFS=)' "${OUT_DIR}/.config" | tr '\n' ' ')"

echo "==> [5/6] Compiling kernel (${LOCALVER}) dengan -j${JOBS}..."
make -j"${JOBS}" "${MAKE_ARGS[@]}" 2>&1 | tee "${KERNEL_DIR}/build.log"

echo "==> [6/6] Packaging AnyKernel3 zip (Rozen Banner + Redmi 10A)..."
IMAGE=""
for cand in Image.gz-dtb Image.gz Image; do
    if [ -f "${OUT_DIR}/arch/arm64/boot/${cand}" ]; then
        IMAGE="${cand}"
        break
    fi
done
if [ -z "${IMAGE}" ]; then
    echo "ERROR: Kernel image tidak ditemukan di ${OUT_DIR}/arch/arm64/boot/"
    exit 1
fi

cd "${AK3_DIR}"
rm -f Image Image.gz Image.gz-dtb zImage *.dtb
cp "${OUT_DIR}/arch/arm64/boot/${IMAGE}" "${AK3_DIR}/${IMAGE}"

cat > "${AK3_DIR}/banner" << 'BANNER_EOF'
    ____
   / __ \____  ____  ___  ____
  / /_/ / __ \/_  / / _ \/ __ \
 / _, _/ /_/ / / /_/  __/ / / /
/_/ |_|\____/ /___/\___/_/ /_/

// Build by @rozendev
// Target device : Redmi 10A (dandelion_c3l2 / blossom)
BANNER_EOF

TAG=""
[ "${SUSFS}" = "true" ] && TAG="${TAG}-SUSFS"
[ "${OC}" = "true" ] && TAG="${TAG}-OC"
[ -z "${TAG}" ] && TAG="-NSU"

if [ "${SUSFS}" = "true" ] && [ "${OC}" = "true" ]; then
    KSTRING="Rozen Kernel Redmi 10A (SUSFS + Tune-able 2.6GHz OC)"
elif [ "${SUSFS}" = "true" ]; then
    KSTRING="Rozen Kernel Redmi 10A (NadekoSU + SUSFS)"
elif [ "${OC}" = "true" ]; then
    KSTRING="Rozen Kernel Redmi 10A (NadekoSU + Tune-able 2.6GHz OC)"
else
    KSTRING="Rozen Kernel Redmi 10A (NadekoSU)"
fi

cat > "${AK3_DIR}/anykernel.sh" << EOF
# AnyKernel3 Ramdisk Mod Script
properties() { '
kernel.string=${KSTRING}
do.devicecheck=1
do.modules=0
do.systemless=1
do.cleanup=1
do.cleanuponabort=0
device.name1=blossom
device.name2=dandelion
device.name3=angelica
device.name4=dandelion_c3l2
device.name5=cattail
supported.versions=
supported.patchlevels=
supported.vendorpatchlevels=
'; }

boot_attributes() {
set_perm_recursive 0 0 755 644 \$RAMDISK/*;
set_perm_recursive 0 0 750 750 \$RAMDISK/init* \$RAMDISK/sbin;
}

BLOCK=/dev/block/platform/bootdevice/by-name/boot;
IS_SLOT_DEVICE=0;
RAMDISK_COMPRESSION=auto;
PATCH_VBMETA_FLAG=auto;

. tools/ak3-core.sh;

dump_boot;
write_boot;
EOF

ZIP_NAME="Rozen${TAG}-Redmi10A-$(date +%y%m%d-%H%M).zip"
zip -r9 "${ROOT_DIR}/${ZIP_NAME}" . -x '*.git*' 'README.md' '*placeholder' '.github*'

echo ""
echo "=========================================="
echo "SELESAI! File siap flash:"
echo "  ${ROOT_DIR}/${ZIP_NAME}"
echo "=========================================="
