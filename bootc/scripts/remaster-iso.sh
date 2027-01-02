#!/bin/bash
# Remaster K4All ISO to include Anaconda addon and kickstart
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOOTC_DIR="$(dirname "$SCRIPT_DIR")"
ISO_DIR="${BOOTC_DIR}/iso"

if [ $# -lt 1 ]; then
    echo "Usage: $0 <input-iso> [output-iso]"
    echo ""
    echo "This script remasters the bootc ISO to include:"
    echo "  - K4All Anaconda addon (updates.img)"
    echo "  - Modified boot parameters"
    exit 1
fi

INPUT_ISO="$(readlink -f "$1")"
OUTPUT_ISO="$(readlink -m "${2:-${INPUT_ISO}}")"

if ! command -v xorriso &>/dev/null; then
    echo "ERROR: xorriso is required. Install it with: dnf install xorriso"
    exit 1
fi

UPDATES_IMG="${ISO_DIR}/images/k4all_updates.img"
if [ ! -f "$UPDATES_IMG" ]; then
    echo "WARNING: ${UPDATES_IMG} not found."
    echo "Build the K4All Anaconda addon first."
    echo "Continuing without addon..."
    UPDATES_IMG=""
fi

WORK_DIR=$(mktemp -d)
# shellcheck disable=SC2064 # WORK_DIR is meant to expand now
trap "rm -rf ${WORK_DIR}" EXIT

echo "=== Remastering K4All ISO ==="
echo "Input: ${INPUT_ISO}"
echo "Output: ${OUTPUT_ISO}"

# Extract the boot flags from the original ISO so we can replay them
echo "Extracting boot configuration..."
BOOT_FLAGS_FILE="${WORK_DIR}/boot_flags.txt"
xorriso -indev "${INPUT_ISO}" -report_el_torito as_mkisofs 2>/dev/null | \
    grep -v "^xorriso\|^lib\|^Drive\|^Media\|^Boot\|^Volume\|^$" > "$BOOT_FLAGS_FILE"

# Get volume label from original ISO for inst.updates reference
VOLID=$(xorriso -indev "${INPUT_ISO}" -pvd_info 2>/dev/null | \
    grep -i "^Volume [Ii]d" | head -1 | sed 's/.*: *//;s/^ *//;s/ *$//;s/^"//;s/"$//;s/'"'"'//g')
echo "Volume ID: ${VOLID}"

# Extract ISO contents
echo "Extracting ISO..."
xorriso -osirrox on -indev "${INPUT_ISO}" -extract / "${WORK_DIR}/iso" 2>&1 | \
    grep -E "UPDATE.*files restored|^$" || true

# Make extracted files writable
chmod -R u+w "${WORK_DIR}/iso"

# Copy updates.img if available
if [ -n "$UPDATES_IMG" ]; then
    echo "Adding K4All Anaconda addon..."
    mkdir -p "${WORK_DIR}/iso/images"
    cp "$UPDATES_IMG" "${WORK_DIR}/iso/images/k4all_updates.img"
fi

# Seconds the boot menu waits before starting the default entry (60 upstream).
BOOT_TIMEOUT="${K4ALL_ISO_BOOT_TIMEOUT:-20}"

# What every entry of the boot menu gets. plymouth, the program of the boot screen, takes
# all that the system writes on its console. When it waits for a key that nobody presses,
# the boot stands still after "Switch Root..." (k4all#363): the installer runs without it.
# systemd.show_status: without plymouth, "quiet" would hide the steps of the boot.
KERNEL_PARAMS=(plymouth.enable=0 systemd.show_status=1)
if [ -n "$UPDATES_IMG" ]; then
    KERNEL_PARAMS+=("inst.updates=hd:LABEL=${VOLID}:/images/k4all_updates.img")
fi

# Add to the kernel lines of a boot menu each parameter that they do not have yet.
add_kernel_params() { # FILE COMMAND (a pattern)
    local param
    for param in "${KERNEL_PARAMS[@]}"; do
        sed -i "/^[[:space:]]*$2 /{/ ${param%%=*}=/!s|\$| ${param}|}" "$1"
    done
}

# Modify GRUB configs — kernel command lines + branding
for grub_cfg in "${WORK_DIR}/iso/EFI/BOOT/grub.cfg" "${WORK_DIR}/iso/boot/grub2/grub.cfg"; do
    if [ -f "$grub_cfg" ]; then
        # shellcheck disable=SC2046 # a fixed path without spaces
        echo "Modifying GRUB config: $(basename $(dirname "$grub_cfg"))/$(basename "$grub_cfg")"
        add_kernel_params "$grub_cfg" 'linux\(efi\)\{0,1\}'
        sed -i "s/^\([[:space:]]*set timeout=\)[0-9]*/\1${BOOT_TIMEOUT}/" "$grub_cfg"
        # Rebrand menu entries: "Install Fedora ..." → "Install K4All ..."
        sed -i "s/Install Fedora[^'\"']*/Install K4All/g" "$grub_cfg"
        sed -i "s/Test this media & install Fedora[^'\"']*/Test this media \& install K4All/g" "$grub_cfg"
        sed -i "s/Troubleshooting Fedora[^'\"']*/Troubleshooting K4All/g" "$grub_cfg"
        sed -i "s/Rescue a Fedora[^'\"']*/Rescue a K4All/g" "$grub_cfg"
    fi
done

# Modify isolinux config for BIOS boot (if present)
ISOLINUX_CFG="${WORK_DIR}/iso/isolinux/isolinux.cfg"
if [ -f "$ISOLINUX_CFG" ]; then
    echo "Modifying isolinux config..."
    add_kernel_params "$ISOLINUX_CFG" append
    # isolinux counts in tenths of a second
    sed -i "s/^\([[:space:]]*timeout \)[0-9]*/\1$((BOOT_TIMEOUT * 10))/" "$ISOLINUX_CFG"
    sed -i 's/Install Fedora[^[:cntrl:]]*/Install K4All/g' "$ISOLINUX_CFG"
    sed -i 's/Test this media & install Fedora[^[:cntrl:]]*/Test this media \& install K4All/g' "$ISOLINUX_CFG"
fi

# Create product.img to rebrand Anaconda UI ("FEDORA" → "K4ALL")
echo "Creating product.img for K4All branding..."
PRODUCT_DIR=$(mktemp -d)
cat > "${PRODUCT_DIR}/.buildstamp" << 'BUILDSTAMP'
[Main]
Product=K4All
Version=2
BugURL=https://github.com/gpillon/fcos-k8s/issues
IsFinal=True
BUILDSTAMP
mkdir -p "${PRODUCT_DIR}/etc/anaconda/product.d"
cat > "${PRODUCT_DIR}/etc/anaconda/product.d/k4all.conf" << 'PRODCONF'
[Product]
product_name = K4All - Kubernetes for All

[Base Product]
product_name = Fedora

[Storage]
file_system_type = xfs

default_partitioning =
    /     (min 25 GiB)

default_scheme = LVM_THINP

[Storage Constraints]
swap_is_recommended = False

min_partition_sizes =
    /      12 GiB

[User Interface]
can_change_users = True

PRODCONF
mkdir -p "${WORK_DIR}/iso/images"
(cd "${PRODUCT_DIR}" && find . | cpio -c -o --quiet | gzip -9) > "${WORK_DIR}/iso/images/product.img"
rm -rf "${PRODUCT_DIR}"

# Copy the original ISO to work dir so we can reference it for boot sectors
# while writing the output (avoids Premature EOF on in-place remaster)
ORIG_ISO_COPY="${WORK_DIR}/original.iso"
cp "${INPUT_ISO}" "${ORIG_ISO_COPY}"

# Rebuild ISO preserving original boot configuration
echo "Rebuilding ISO..."
cd "${WORK_DIR}/iso"

# Build the xorriso command from extracted boot flags, replacing references
# to the original ISO with our safe copy
XORRISO_ARGS=()
while IFS= read -r line; do
    line="${line//${INPUT_ISO}/${ORIG_ISO_COPY}}"
    eval "XORRISO_ARGS+=( $line )" 2>/dev/null || true
done < "$BOOT_FLAGS_FILE"

xorriso -as mkisofs \
    -o "${OUTPUT_ISO}" \
    -R -J \
    "${XORRISO_ARGS[@]}" \
    .

echo ""
echo "=== Remaster complete ==="
echo "Output: ${OUTPUT_ISO}"
echo ""
echo "Boot the ISO and the K4All Anaconda addon will be loaded automatically."
