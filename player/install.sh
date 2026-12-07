#!/bin/bash
# Pocket player: turns a fresh Raspberry Pi OS Lite (64-bit, Bookworm or Trixie)
# into the player. Run it from this folder, twice: sudo ./install.sh
#   phase 1: packages, the player user, a one-time repartitioning step -> reboot
#            (the next boot shrinks the root to 8 GB and makes /data from the rest)
#   phase 2: /data, the app, system files, read-only root, services -> reboot
# The phase is picked by itself (no partition 3 yet = phase 1). Safe to run again,
# e.g. in maintenance mode to update system files.
#   --dry-run    show what would be done; change nothing
#   --phase N    run phase N whatever the card looks like (with --dry-run: a preview)
#   --yes        reboot at the end without asking
set -euo pipefail
export LC_ALL=C.UTF-8

HERE=$(cd "$(dirname "$0")" && pwd)
SYS=$HERE/system
BOOT=${PP_BOOT:-/boot/firmware}         # tests point this at a copy
DISK=/dev/mmcblk0
DATA=/data
LIB=/usr/local/lib/pocketplayer
SHARE=/usr/local/share/pocketplayer
VENV=$DATA/app/venv
DRY=0 PHASE="" YES=0
NOTES=()

while [ $# -gt 0 ]; do
    case $1 in
        --dry-run) DRY=1 ;;
        --phase) PHASE=${2:-}; shift ;;
        --yes) YES=1 ;;
        -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
        *) echo "unknown option: $1 (see --help)" >&2; exit 64 ;;
    esac
    shift
done
case $PHASE in ""|1|2) ;; *) echo "--phase is 1 or 2" >&2; exit 64 ;; esac

say()  { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die()  { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
note() { NOTES+=("$*"); }
need() { if [ $DRY = 1 ]; then warn "$* (a real run stops here)"; else die "$*"; fi; }

run() {                                 # a command that changes something
    if [ $DRY = 1 ]; then printf '  $'; printf ' %q' "$@"; printf '\n'; else "$@"; fi
}

put() {                                 # put SRC DEST MODE: one root-owned file
    if [ $DRY = 1 ]; then printf '  install %s (%s)\n' "$2" "$3"; return; fi
    install -D -m "$3" -o root -g root "$1" "$2"
}

put_player() {                          # put_player SRC DEST: a private file of the player
    if [ $DRY = 1 ]; then printf '  install %s (player, 0600)\n' "$2"; return; fi
    install -m 0600 -o player -g player "$1" "$2"
}

ask_reboot() {
    step "Done"
    say "$1"
    [ $DRY = 1 ] && return 0
    if [ $YES = 1 ]; then systemctl reboot; return 0; fi
    if [ -t 0 ]; then
        read -r -p "Перезагрузить сейчас? [Y/n] " answer
        case $answer in [nN]*) say "Перезагрузи потом: sudo reboot" ;; *) systemctl reboot ;; esac
    fi
}

# -- checks ----------------------------------------------------------------------------------

checks() {
    step "Checks"
    [ "$(id -u)" = 0 ] || need "run me as root: sudo ./install.sh"
    grep -qa "Raspberry Pi" /proc/device-tree/model 2>/dev/null || need "this is not a Raspberry Pi"
    [ "$(uname -m)" = aarch64 ] || need "the 64-bit Raspberry Pi OS is needed (this is $(uname -m))"
    CODENAME=$(sed -n 's/^VERSION_CODENAME=//p' /etc/os-release 2>/dev/null | tr -d '"')
    case $CODENAME in
        bookworm|trixie) say "  Raspberry Pi OS $CODENAME" ;;
        *) need "Raspberry Pi OS Bookworm or Trixie is needed (this is '${CODENAME:-unknown}')" ;;
    esac
    if [ ! -f "$BOOT/config.txt" ] || [ ! -f "$BOOT/cmdline.txt" ]; then
        need "no config.txt and cmdline.txt in $BOOT"
    fi
    local root_dev
    root_dev=$(findmnt -no SOURCE / || true)
    case $root_dev in
        "$DISK"p2) say "  root on $root_dev" ;;
        overlay) need "the root is read-only now: turn on maintenance (Настройки → Обслуживание) and run me again" ;;
        *) need "the root should be ${DISK}p2 (the SD card), it is '$root_dev'" ;;
    esac
    if [ -z "$PHASE" ]; then
        if [ -b "${DISK}p3" ]; then PHASE=2; else PHASE=1; fi
    fi
    say "  phase $PHASE"
}

# -- phase 1 ---------------------------------------------------------------------------------

REQUIRED=(libmpv2 python3-venv wpasupplicant systemd-resolved rfkill fdisk e2fsprogs initramfs-tools
          rsync sudo openssh-server)
# apt package:pip name. Missing from apt -> pip installs it in phase 2.
PYTHON=(python3-gpiozero:gpiozero python3-lgpio:lgpio python3-rpi-lgpio:rpi-lgpio python3-pil:pillow
        python3-mutagen:mutagen python3-smbus2:smbus2 python3-spidev:spidev python3-requests:requests
        python3-socks:PySocks python3-typing-extensions:typing-extensions python3-cbor2:cbor2)

packages() {
    step "Packages (a few minutes)"
    run apt-get update
    local pkgs=() p
    for p in "${REQUIRED[@]}"; do
        if [ $DRY = 1 ] || apt-cache show "$p" >/dev/null 2>&1; then pkgs+=("$p"); else need "package $p is not in apt"; fi
    done
    for p in "${PYTHON[@]}"; do
        if [ $DRY = 1 ] || apt-cache show "${p%%:*}" >/dev/null 2>&1; then
            pkgs+=("${p%%:*}")
        else
            warn "${p%%:*} is not in apt; pip will install ${p#*:} in phase 2"
        fi
    done
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${pkgs[@]}"
}

player_user() {
    step "User player (SSH and SFTP: music, settings, updates)"
    if id player >/dev/null 2>&1; then
        say "  exists"
    else
        run useradd -M -d "$DATA" -s /bin/bash -U -c "Pocket player" player
    fi
    local g
    for g in gpio spi i2c audio; do
        if getent group "$g" >/dev/null; then run usermod -aG "$g" player; else warn "no group $g"; fi
    done
    if [ "$(passwd -S player 2>/dev/null | awk '{print $2}')" = P ]; then
        say "  password is set"
    elif [ $DRY = 1 ]; then
        say "  would ask for the password of player"
    elif [ -t 0 ]; then
        say "Пароль для входа player по SSH (им копируешь музыку):"
        until passwd player; do :; done
    else
        warn "no terminal to ask for a password"
        note "Задай пароль player: sudo passwd player"
    fi
}

install_lib() {
    put "$SYS/lib/wificonf.py" "$LIB/wificonf.py" 0755
    put "$SYS/lib/bootcfg.py" "$LIB/bootcfg.py" 0755
}

bootcfg() {                             # bootcfg PHASE [--keep-initramfs]
    if [ $DRY = 1 ]; then
        python3 "$SYS/lib/bootcfg.py" "$BOOT" "$@" --dry-run | sed 's/^/  /'
    else
        python3 "$LIB/bootcfg.py" "$BOOT" "$@"
    fi
}

repartition_step() {
    step "Repartitioning at the next boot: root 8 GB, the rest of the card is /data"
    local used size
    used=$(df -BM --output=used / | tail -n 1 | tr -dc 0-9)
    size=$(blockdev --getsize64 "$DISK" 2>/dev/null || echo 0)
    say "  root uses ${used} MiB, the card is $((size / 1073741824)) GiB"
    [ "$used" -lt 7168 ] || need "the root uses ${used} MiB; it must fit in 8 GiB with room to spare"
    [ "$size" -ge $((10 * 1073741824)) ] || need "the card is too small: 16 GB or more is needed"
    put "$SYS/sbin/pp-repart" /usr/local/sbin/pp-repart 0755
    put "$SYS/initramfs/hooks/pocketplayer-repart" /etc/initramfs-tools/hooks/pocketplayer-repart 0755
    put "$SYS/initramfs/scripts/local-premount/pocketplayer-repart" \
        /etc/initramfs-tools/scripts/local-premount/pocketplayer-repart 0755
    install_lib
    bootcfg 1
    run update-initramfs -u -k all
    if [ $DRY = 0 ]; then
        # the firmware loads initramfs8 next to kernel8.img (64-bit Zero 2 W)
        lsinitramfs "$BOOT/initramfs8" 2>/dev/null | grep -q 'sbin/pp-repart' ||
            die "$BOOT/initramfs8 has no pp-repart; the repartitioning would not run"
        say "  initramfs8 is ready"
    fi
}

phase1() {
    packages
    player_user
    repartition_step
    ask_reboot "Фаза 1 готова. После перезагрузки (около минуты дольше обычного: разметка)
снова зайди по SSH и запусти: cd $HERE && sudo ./install.sh"
}

# -- phase 2 ---------------------------------------------------------------------------------

data_partition() {
    step "/data"
    local p3=${DISK}p3 label uuid
    label=$(blkid -s LABEL -o value "$p3" 2>/dev/null || true)
    if [ "$label" != data ]; then
        [ -f /run/pocketplayer-repart.log ] && sed 's/^/  repart: /' /run/pocketplayer-repart.log
        need "partition 3 is not the player's data partition (label '$label')"
    fi
    uuid=$(blkid -s PARTUUID -o value "$p3" 2>/dev/null || echo "?")
    if grep -qE '^[^#[:space:]]+[[:space:]]+/data[[:space:]]' /etc/fstab; then
        say "  already in /etc/fstab"
    elif [ $DRY = 1 ]; then
        say "  add to /etc/fstab: PARTUUID=$uuid /data ext4 noatime,commit=60 0 2"
    else
        printf 'PARTUUID=%s  /data  ext4  noatime,commit=60  0  2\n' "$uuid" >> /etc/fstab
        systemctl daemon-reload
    fi
    run mkdir -p "$DATA"
    mountpoint -q "$DATA" || run mount "$DATA"
    local d
    for d in music cache cache/yandex cache/covers state logs app app/new; do
        run install -d -o player -g player -m 0755 "$DATA/$d"
    done
    run install -d -o player -g player -m 0700 "$DATA/config"
    run install -d -o root -g root -m 0755 "$DATA/system"
}

app_code() {
    step "The app in $DATA/app (pip: a few minutes)"
    run rsync -a --delete --exclude __pycache__ "$HERE/pocketplayer" "$DATA/app/src/"
    run install -m 0644 "$HERE/config.example.toml" "$DATA/app/src/config.example.toml"
    [ -x "$VENV/bin/python" ] || run python3 -m venv --system-site-packages "$VENV"
    local pip=(luma.oled python-mpv "yandex-music>=3.2") p
    for p in "${PYTHON[@]}"; do
        dpkg-query -W -f='${Status}' "${p%%:*}" 2>/dev/null | grep -q "ok installed" || pip+=("${p#*:}")
    done
    run "$VENV/bin/pip" install --no-cache-dir --disable-pip-version-check -q "${pip[@]}"
    run "$VENV/bin/python" -m compileall -q "$DATA/app/src"
    run chown -R player:player "$DATA/app"
    if [ $DRY = 1 ]; then
        say "  $ (as player) python -m pocketplayer --selftest"
    else
        (cd "$DATA/app/src" && runuser -u player -- env PLAYER_DATA="$DATA" "$VENV/bin/python" -m pocketplayer --selftest) ||
            die "the app does not start (selftest above); nothing else was changed"
    fi
}

system_files() {
    step "System files"
    install_lib
    local f
    for f in player-sys player-early player-rescue pp-repart; do
        put "$SYS/sbin/$f" "/usr/local/sbin/$f" 0755
    done
    put "$SYS/sbin/overlay-init" /sbin/overlay-init 0755          # cmdline.txt: init=/sbin/overlay-init
    for f in "$SYS"/units/*.service; do
        put "$f" "/etc/systemd/system/$(basename "$f")" 0644
    done
    put "$SYS/conf/journald.conf" /etc/systemd/journald.conf.d/pocketplayer.conf 0644
    put "$SYS/conf/system.conf" /etc/systemd/system.conf.d/pocketplayer.conf 0644
    put "$SYS/conf/30-wlan0.network" /etc/systemd/network/30-wlan0.network 0644
    put "$SYS/conf/sshd.conf" /etc/ssh/sshd_config.d/pocketplayer.conf 0644
    put "$SYS/conf/90-pocketplayer-wifi.rules" /etc/udev/rules.d/90-pocketplayer-wifi.rules 0644
    put "$SYS/conf/modules.conf" /etc/modules-load.d/pocketplayer.conf 0644
    command -v visudo >/dev/null && { visudo -cqf "$SYS/conf/sudoers" || die "sudoers file is broken"; }
    put "$SYS/conf/sudoers" /etc/sudoers.d/pocketplayer 0440
    put "$SYS/shutdown/player-offscreen" /usr/lib/systemd/system-shutdown/player-offscreen 0755
    if [ $DRY = 1 ]; then
        say "  $ python -m pocketplayer.power.offscreen $SHARE/off.rgb565"
    else
        (cd "$DATA/app/src" && PLAYER_DATA="$DATA" "$VENV/bin/python" -m pocketplayer.power.offscreen "$SHARE/off.rgb565")
    fi
    run mkdir -p /media/root-ro /media/root-rw                    # overlay-init moves its layers here
    # no RTC: the clock can be behind the last mount time; e2fsck must not mind
    if ! grep -qs broken_system_clock /etc/e2fsck.conf; then
        if [ $DRY = 1 ]; then say "  /etc/e2fsck.conf: broken_system_clock = 1"
        else printf '\n[options]\n\tbroken_system_clock = 1\n' >> /etc/e2fsck.conf; fi
    fi
    run ssh-keygen -A
}

network_files() {
    step "Wi-Fi: wpa_supplicant + systemd-networkd, off until the player needs it"
    run mkdir -p /etc/wpa_supplicant
    run ln -sfn /run/pocketplayer/wpa.conf /etc/wpa_supplicant/wpa_supplicant-wlan0.conf
    run ln -sfn /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
}

config_files() {
    step "Settings in $DATA/config"
    local tmp cc home
    tmp=$(mktemp)
    if [ -s "$DATA/config/wifi.conf" ]; then
        say "  wifi.conf exists"
    else
        cc=$(sed -n 's/.*cfg80211.ieee80211_regdom=\([A-Za-z][A-Za-z]\).*/\1/p' "$BOOT/cmdline.txt")
        python3 "$SYS/lib/wificonf.py" from-nm "$cc" /etc/NetworkManager/system-connections \
            /run/NetworkManager/system-connections > "$tmp"
        say "  wifi.conf from NetworkManager: $(grep -c '^\[\[network\]\]' "$tmp") network(s)"
        if grep -q 'Имя сети\|впиши' "$tmp"; then
            note "Впиши Wi-Fi в $DATA/config/wifi.conf (имя и пароль сети)"
        fi
        put_player "$tmp" "$DATA/config/wifi.conf"
    fi
    if [ -s "$DATA/config/player.toml" ]; then
        say "  player.toml exists"
    else
        put_player "$HERE/config.example.toml" "$DATA/config/player.toml"
        note "Токен Яндекса: впиши в $DATA/config/player.toml, раздел [yandex], token"
    fi
    home=$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)
    if [ ! -s "$DATA/config/authorized_keys" ] && [ -s "$home/.ssh/authorized_keys" ]; then
        put_player "$home/.ssh/authorized_keys" "$DATA/config/authorized_keys"
        say "  the SSH keys of ${SUDO_USER:-root} also open player"
    fi
    rm -f "$tmp"
}

boot_files() {
    step "Boot: config.txt, cmdline.txt (read-only root, serial console)"
    local kcfg keep=()
    kcfg=/boot/config-$(uname -r)
    if grep -qs '^CONFIG_EXT4_FS=y' "$kcfg" && grep -qs '^CONFIG_MMC_BLOCK=y' "$kcfg" &&
            grep -Eqs '^CONFIG_MMC_BCM2835=y|^CONFIG_MMC_SDHCI_IPROC=y' "$kcfg"; then
        say "  the kernel mounts the root by itself: no initramfs (faster boot)"
    else
        keep=(--keep-initramfs)
        say "  keeping the initramfs: cannot tell that the kernel boots without it"
    fi
    bootcfg 2 "${keep[@]}"
    run rm -f /etc/initramfs-tools/hooks/pocketplayer-repart \
        /etc/initramfs-tools/scripts/local-premount/pocketplayer-repart
    if [ ${#keep[@]} -gt 0 ]; then run update-initramfs -u -k all; fi
}

MASK=(NetworkManager.service NetworkManager-wait-online.service NetworkManager-dispatcher.service
      ModemManager.service wpa_supplicant.service bluetooth.service hciuart.service
      avahi-daemon.service avahi-daemon.socket triggerhappy.service triggerhappy.socket
      cron.service rsyslog.service dphys-swapfile.service
      apt-daily.timer apt-daily-upgrade.timer man-db.timer e2scrub_all.timer e2scrub_reap.service
      fstrim.timer dpkg-db-backup.timer logrotate.timer
      keyboard-setup.service console-setup.service getty@tty1.service
      plymouth-start.service plymouth-read-write.service plymouth-quit.service plymouth-quit-wait.service
      cloud-init.service cloud-init-local.service cloud-init-main.service cloud-init-network.service
      cloud-config.service cloud-final.service
      userconfig.service sshswitch.service regenerate_ssh_host_keys.service rpi-eeprom-update.service
      systemd-networkd-wait-online.service systemd-rfkill.service systemd-rfkill.socket)
OFF=(ssh.service ssh.socket systemd-timesyncd.service)          # started by player-sys when needed
ON=(systemd-networkd.service systemd-resolved.service player-early.service player.service)

present() { systemctl list-unit-files --no-legend "$1" 2>/dev/null | grep -q .; }

services() {
    step "Services: only what the player needs"
    local u mask=() off=()
    for u in "${MASK[@]}"; do if [ $DRY = 1 ] || present "$u"; then mask+=("$u"); fi; done
    for u in "${OFF[@]}"; do if [ $DRY = 1 ] || present "$u"; then off+=("$u"); fi; done
    if [ -x /sbin/dphys-swapfile ] && [ $DRY = 0 ]; then
        dphys-swapfile swapoff || true
        dphys-swapfile uninstall || true                       # no swap file on a read-only root
    fi
    [ -d /etc/cloud ] && run touch /etc/cloud/cloud-init.disabled
    run systemctl daemon-reload
    run systemctl mask "${mask[@]}"
    run systemctl disable "${off[@]}"
    run systemctl enable "${ON[@]}"
    run systemctl set-default multi-user.target
}

phase2() {
    data_partition
    app_code
    system_files
    network_files
    config_files
    boot_files
    services
    local msg="Фаза 2 готова. После перезагрузки корень только для чтения, Wi-Fi и SSH выключены.
Музыка, токен и настройки: меню «Режим загрузки» → SFTP player@<IP с экрана>, папка $DATA.
Менять систему: Настройки → Обслуживание (корень на запись, SSH для ${SUDO_USER:-admin})."
    if [ ${#NOTES[@]} -gt 0 ]; then
        msg+=$'\n\nСделай ещё:'
        local n
        for n in "${NOTES[@]}"; do msg+=$'\n  - '"$n"; done
    fi
    ask_reboot "$msg"
}

checks
[ $DRY = 1 ] && say "  dry run: nothing will be changed"
if [ "$PHASE" = 1 ]; then phase1; else phase2; fi
