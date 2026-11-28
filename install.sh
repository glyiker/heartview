#!/bin/sh
# (Re)install Heartview for the current user. Safe to run again; hearts are kept
# separately in ~/.local/share/heartview/hearts.db.
set -eu
here=$(cd "$(dirname "$0")" && pwd)

# uv uses an installed Python 3.12, or downloads one if there is none.
[ -x "$here/.venv/bin/python" ] || uv venv --python 3.12 "$here/.venv"
VIRTUAL_ENV="$here/.venv" uv pip install -r "$here/requirements.txt"

mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" \
         "$HOME/.local/share/icons/hicolor/scalable/apps"

cat > "$HOME/.local/bin/heartview" <<EOF
#!/bin/sh
exec "$here/.venv/bin/python" "$here/heartview.py" "\$@"
EOF
chmod +x "$HOME/.local/bin/heartview"
cp "$here/icon.svg" "$HOME/.local/share/icons/hicolor/scalable/apps/heartview.svg"

types="image/jpeg;image/png;image/gif;image/bmp;image/webp;image/tiff;image/heic;image/heif;image/avif;image/jxl;image/jp2;image/svg+xml;image/vnd.microsoft.icon;image/x-tga;image/vnd.adobe.photoshop;image/x-portable-pixmap;image/qoi;"
types="${types}image/x-sony-arw;image/x-canon-cr2;image/x-canon-cr3;image/x-canon-crw;image/x-nikon-nef;image/x-adobe-dng;image/x-fuji-raf;image/x-olympus-orf;image/x-panasonic-rw2;image/x-pentax-pef;image/x-samsung-srw;"
types="${types}video/mp4;video/quicktime;video/x-m4v;video/x-matroska;video/webm;video/x-msvideo;video/x-ms-wmv;video/x-flv;video/mpeg;video/mp2t;video/3gpp;video/3gpp2;video/ogg;"

cat > "$HOME/.local/share/applications/heartview.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Heartview
Exec=$HOME/.local/bin/heartview %f
Icon=heartview
Terminal=false
Categories=Graphics;Viewer;AudioVideo;
StartupWMClass=heartview
MimeType=$types
EOF
if command -v update-desktop-database >/dev/null; then
    update-desktop-database "$HOME/.local/share/applications"
fi
echo "Installed. Run: heartview"
