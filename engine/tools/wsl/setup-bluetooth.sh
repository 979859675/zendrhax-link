#!/bin/sh
# Prepara el Bluetooth dentro de WSL para emparejar con el SDK oficial.
# Se ejecuta como root, con el adaptador ya pasado a WSL (usbipd attach).
# Descarga de kernel.org solo el firmware del adaptador RTL8852CU.
set -u

BASE=https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain/rtl_bt
mkdir -p /lib/firmware/rtl_bt
cd /lib/firmware/rtl_bt || exit 1
for f in rtl8852cu_fw_v2.bin rtl8852cu_fw.bin rtl8852cu_config.bin; do
    if [ -s "$f" ]; then
        echo "ya está: $f"
    elif curl -fsSL -o "$f.tmp" "$BASE/$f"; then
        mv "$f.tmp" "$f"
        echo "descargado: $f ($(stat -c %s "$f") bytes)"
    else
        rm -f "$f.tmp"
        echo "no disponible: $f"
    fi
done

# El móvil Android escribe paquetes grandes; BlueZ necesita este MTU (lo hace el instalador oficial).
CONF=/etc/bluetooth/main.conf
if ! grep -q '^ExchangeMTU = 256' "$CONF" 2>/dev/null; then
    if grep -q '^\[GATT\]' "$CONF" 2>/dev/null; then
        sed -i '/^\[GATT\]/a ExchangeMTU = 256' "$CONF"
    else
        printf '\n[GATT]\nExchangeMTU = 256\n' >> "$CONF"
    fi
    echo "ExchangeMTU = 256 añadido"
fi

# El núcleo de WSL no lee /lib/firmware de la distribución; sí lee /mnt/wsl,
# que es temporal (se pierde al apagar WSL), así que se copia en cada arranque.
FW=/mnt/wsl/muse-fw
mkdir -p "$FW/rtl_bt"
cp /lib/firmware/rtl_bt/rtl8852cu_* "$FW/rtl_bt/"
printf '%s' "$FW" > /sys/module/firmware_class/parameters/path

rmmod btusb 2>/dev/null
sleep 1
modprobe btusb
sleep 6
systemctl restart bluetooth
sleep 3
echo "--- núcleo"
dmesg | grep -iE 'hci0' | tail -6
echo "--- bluetooth: $(systemctl is-active bluetooth)"
bluetoothctl show 2>&1 | grep -E 'Controller|Powered|Roles|SupportedInstances'
