#!/usr/bin/env bash
# Build the .deb without debhelper: stage a tree, then let dpkg-deb pack it.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(python3 -c "import re,sys;print(re.search(r'__version__ = \"([^\"]+)\"', open('$HERE/app/kotobkast/__init__.py').read()).group(1))")"
PKG="kotobkast"
ARCH="all"
# /workspace can be a network mount where chmod is a no-op, so allow a local build dir.
BUILD="${BUILD_DIR:-$HERE/build}"
ROOT="$BUILD/${PKG}_${VERSION}_${ARCH}"

rm -rf "$BUILD"
mkdir -p "$ROOT/DEBIAN" \
         "$ROOT/usr/bin" \
         "$ROOT/usr/share/$PKG/app" \
         "$ROOT/usr/share/applications" \
         "$ROOT/usr/share/pixmaps" \
         "$ROOT/usr/share/icons/hicolor/scalable/apps" \
         "$ROOT/usr/share/doc/$PKG"

for size in 48 64 128 256 512; do
  mkdir -p "$ROOT/usr/share/icons/hicolor/${size}x${size}/apps"
done

# code
cp -r "$HERE/app/kotobkast" "$ROOT/usr/share/$PKG/app/"
find "$ROOT/usr/share/$PKG" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$ROOT/usr/share/$PKG" -name '*.pyc' -delete

# launcher
cat > "$ROOT/usr/bin/kotobkast" <<'LAUNCH'
#!/bin/sh
# KotobKast launcher
export PYTHONPATH="/usr/share/kotobkast/app${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m kotobkast "$@"
LAUNCH
chmod 0755 "$ROOT/usr/bin/kotobkast"

# data files are readable, not executable
find "$ROOT/usr/share" -type f -exec chmod 0644 {} +

# desktop entry, icon, docs
install -m 0644 "$HERE/packaging/kotobkast.desktop" "$ROOT/usr/share/applications/kotobkast.desktop"
install -m 0644 "$HERE/packaging/kotobkast.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/kotobkast.svg"
for size in 48 64 128 256 512; do
  install -m 0644 "$HERE/packaging/icons/kotobkast-${size}.png" \
    "$ROOT/usr/share/icons/hicolor/${size}x${size}/apps/kotobkast.png"
done
# older shells look in pixmaps first
install -m 0644 "$HERE/packaging/icons/kotobkast-256.png" "$ROOT/usr/share/pixmaps/kotobkast.png"
install -m 0644 "$HERE/README.md" "$ROOT/usr/share/doc/$PKG/README.md"
install -m 0644 "$HERE/packaging/debian/copyright" "$ROOT/usr/share/doc/$PKG/copyright"
install -m 0644 "$HERE/LICENSE" "$ROOT/usr/share/doc/$PKG/LICENSE"

# control files
install -m 0644 "$HERE/packaging/debian/control" "$ROOT/DEBIAN/control"
sed -i "/^Package: $PKG$/a Version: $VERSION" "$ROOT/DEBIAN/control"

SIZE="$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)"
printf 'Installed-Size: %s\n' "$SIZE" >> "$ROOT/DEBIAN/control"

cat > "$ROOT/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
if [ -x /usr/bin/update-desktop-database ]; then
  update-desktop-database -q /usr/share/applications || true
fi
if [ -x /usr/bin/gtk-update-icon-cache ]; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
exit 0
POST
cat > "$ROOT/DEBIAN/prerm" <<'PRE'
#!/bin/sh
set -e
exit 0
PRE
chmod 0755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm"

dpkg-deb --build --root-owner-group "$ROOT" "$BUILD/${PKG}_${VERSION}_${ARCH}.deb"
echo "built: $BUILD/${PKG}_${VERSION}_${ARCH}.deb"
