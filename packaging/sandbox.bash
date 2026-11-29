# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
# The bubblewrap sandbox, shared by ./run-sandboxed.sh and the AppImage. Source this file and
# call `yamori_sandbox_args ROOT`; it fills the SANDBOX_ARGS array.
#   * ROOT is the only writable location
#   * your home directory, other users' files and /tmp are invisible
#   * system directories are mounted read-only; no D-Bus, no other processes visible
#   * network is kept (needed to reach X), everything else is unshared
# Inside the sandbox the app cannot start your browser; confirmed links are copied to the
# clipboard instead.

yamori_sandbox_args() {
    local root="$1"
    local runtime_dir="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    local path node module socket display_number

    SANDBOX_ARGS=(
        --die-with-parent
        --new-session
        --unshare-all
        --share-net
        --cap-drop ALL
        --ro-bind /usr /usr
        --symlink usr/bin /bin
        --symlink usr/sbin /sbin
        --symlink usr/lib /lib
        --symlink usr/lib64 /lib64
        --proc /proc
        --dev /dev
        --dev-bind-try /dev/dri /dev/dri
        --ro-bind-try /sys/dev /sys/dev
        --ro-bind-try /sys/devices /sys/devices
        --ro-bind-try /sys/bus/pci /sys/bus/pci
        --ro-bind-try /sys/class/drm /sys/class/drm
        --tmpfs /tmp
        --tmpfs /run
        --dir "$runtime_dir"
        --chmod 0700 "$runtime_dir"
        --bind "$root" "$root"
        --setenv HOME "$root/.runtime/home"
        --setenv XDG_RUNTIME_DIR "$runtime_dir"
        --setenv YAMORI_SANDBOX 1
        --unsetenv DBUS_SESSION_BUS_ADDRESS
        --unsetenv SESSION_MANAGER
        --chdir "$root"
    )

    # Minimal /etc: name resolution, TLS roots, fonts, time zone. Nothing else.
    for path in /etc/resolv.conf /etc/hosts /etc/nsswitch.conf /etc/host.conf /etc/gai.conf \
                /etc/ssl /etc/ca-certificates /etc/pki /etc/fonts /etc/localtime /etc/machine-id \
                /etc/passwd /etc/group /etc/ld.so.cache /etc/alsa /etc/pulse; do
        SANDBOX_ARGS+=(--ro-bind-try "$path" "$path")
    done
    # GPU: NVIDIA's proprietary driver uses its own device nodes besides /dev/dri, and reads
    # its module parameters from sysfs. Only the NVIDIA modules are exposed, not /sys/module.
    for node in /dev/nvidia0 /dev/nvidiactl /dev/nvidia-modeset /dev/nvidia-uvm; do
        SANDBOX_ARGS+=(--dev-bind-try "$node" "$node")
    done
    for module in nvidia nvidia_drm nvidia_modeset; do
        SANDBOX_ARGS+=(--ro-bind-try "/sys/module/$module" "/sys/module/$module")
    done
    # systemd-resolved stub, if resolv.conf points there.
    SANDBOX_ARGS+=(--ro-bind-try /run/systemd/resolve /run/systemd/resolve)

    # Display: Wayland socket, or X11 as fallback.
    if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
        socket="$WAYLAND_DISPLAY"
        [[ "$socket" = /* ]] || socket="$runtime_dir/$socket"
        SANDBOX_ARGS+=(--ro-bind "$socket" "$runtime_dir/wayland-0" --setenv WAYLAND_DISPLAY wayland-0)
    fi
    if [[ -n "${DISPLAY:-}" ]]; then
        display_number="${DISPLAY##*:}"
        display_number="${display_number%%.*}"
        SANDBOX_ARGS+=(--ro-bind-try "/tmp/.X11-unix/X$display_number" "/tmp/.X11-unix/X$display_number")
        if [[ -n "${XAUTHORITY:-}" && -f "$XAUTHORITY" ]]; then
            SANDBOX_ARGS+=(--ro-bind "$XAUTHORITY" "$root/.runtime/Xauthority"
                           --setenv XAUTHORITY "$root/.runtime/Xauthority")
        fi
    fi
    # Audio for video playback (PipeWire / PulseAudio sockets only).
    SANDBOX_ARGS+=(--ro-bind-try "$runtime_dir/pipewire-0" "$runtime_dir/pipewire-0")
    SANDBOX_ARGS+=(--ro-bind-try "$runtime_dir/pulse/native" "$runtime_dir/pulse/native")

    mkdir -p "$root/.runtime/home"
    touch "$root/.runtime/Xauthority"
}
