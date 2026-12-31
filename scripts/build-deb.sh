#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="0.2.10"
PKG_NAME="netsword_${VERSION}_arm64.deb"
STAGE="${ROOT_DIR}/pkg_stage_tmp"

rm -rf "${STAGE}"
mkdir -p "${STAGE}/DEBIAN"
mkdir -p "${STAGE}/usr/bin"
mkdir -p "${STAGE}/usr/lib/netsword/netsword"
mkdir -p "${STAGE}/usr/share/netsword/fonts"
mkdir -p "${STAGE}/usr/share/APPLaunch/applications"
mkdir -p "${STAGE}/usr/share/APPLaunch/bin"
mkdir -p "${STAGE}/usr/share/APPLaunch/share/images"

cp "${ROOT_DIR}/packaging/DEBIAN/control" "${STAGE}/DEBIAN/control"
for s in postinst postrm; do
  cp "${ROOT_DIR}/packaging/DEBIAN/${s}" "${STAGE}/DEBIAN/${s}"
  chmod 0755 "${STAGE}/DEBIAN/${s}"
done

cp "${ROOT_DIR}/packaging/usr/bin/netsword-ui" "${STAGE}/usr/bin/netsword-ui"
chmod 0755 "${STAGE}/usr/bin/netsword-ui"

cp "${ROOT_DIR}/netsword/"*.py "${STAGE}/usr/lib/netsword/netsword/"
cp "${ROOT_DIR}/netsword/web_index.html" "${STAGE}/usr/lib/netsword/netsword/"

cp "${ROOT_DIR}/assets/oui.bin" "${STAGE}/usr/share/netsword/oui.bin"
cp "${ROOT_DIR}/assets/OUI-NOTICE.txt" "${STAGE}/usr/share/netsword/OUI-NOTICE.txt"
cp "${ROOT_DIR}/assets/fonts/DroidSansFallbackFull.ttf" "${STAGE}/usr/share/netsword/fonts/"
cp "${ROOT_DIR}/assets/fonts/DejaVuSans.ttf" "${STAGE}/usr/share/netsword/fonts/"

cp "${ROOT_DIR}/assets/netsword.png" "${STAGE}/usr/share/APPLaunch/share/images/netsword.png"
cp "${ROOT_DIR}/packaging/usr/share/APPLaunch/applications/netsword.desktop" "${STAGE}/usr/share/APPLaunch/applications/netsword.desktop"
cp "${ROOT_DIR}/packaging/usr/share/APPLaunch/bin/NetSword" "${STAGE}/usr/share/APPLaunch/bin/NetSword"
chmod 0755 "${STAGE}/usr/share/APPLaunch/bin/NetSword"

cp "$ROOT_DIR/packaging/49-netsword.rules" "$STAGE/usr/share/netsword/49-netsword.rules"
chmod 0644 "$STAGE/usr/share/netsword/49-netsword.rules"

dpkg-deb --build --root-owner-group "${STAGE}" "${ROOT_DIR}/${PKG_NAME}"
python3 "$ROOT_DIR/scripts/check-store.py" --strict "$ROOT_DIR/$PKG_NAME"
sha256sum "${ROOT_DIR}/${PKG_NAME}" > "${ROOT_DIR}/${PKG_NAME}.sha256"
rm -rf "${STAGE}"
echo "Built ${ROOT_DIR}/${PKG_NAME}"
