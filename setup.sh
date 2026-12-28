#!/bin/sh
set -eu
[ "$(id -u)" = 0 ] || { echo "Run setup with sudo" >&2; exit 1; }
repo=/opt/minecraft-manager
test -f "$repo/src/minecraft_manager/cli.py"
id minecraft >/dev/null
getent group minecraft >/dev/null
for tool in screen git mrpack-install python3 sudo flock; do command -v "$tool" >/dev/null; done
for dir in "$repo" "$repo/servers" "$repo/backups"; do
    [ ! -L "$dir" ] || exit 1
    if [ ! -d "$dir" ]; then
        install -d -m 750 -o minecraft -g minecraft "$dir"
    elif [ "$dir" != "$repo" ]; then
        chown minecraft:minecraft "$dir"
        chmod 750 "$dir"
    fi
    sudo -u minecraft test -x "$dir" && sudo -u minecraft test -w "$dir" ||
        { echo "minecraft needs write and search access to $dir"; exit 1; }
done
target=/usr/local/bin/mc
if [ -L "$target" ] || { [ -e "$target" ] && ! grep -qx '# minecraft-manager wrapper' "$target"; }; then
    echo "Existing $target preserved. Resolve the command conflict manually." >&2
    exit 1
fi
tmp=$(mktemp /usr/local/bin/.minecraft-manager.XXXXXX)
cat > "$tmp" <<'EOF'
#!/bin/sh
# minecraft-manager wrapper
set -eu
if [ "$(id -un)" != minecraft ]; then
    exec sudo -H -u minecraft -- /usr/local/bin/mc "$@"
fi
umask 027
cd /opt/minecraft-manager/src
exec /usr/bin/python3 -E -s -m minecraft_manager.cli "$@"
EOF
chmod 755 "$tmp"
mv -T "$tmp" "$target"
