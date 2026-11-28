# Heartview

A photo and video viewer for Linux for going through a folder, hearting the ones
you like, and keeping those hearts.

Open any file, arrow through the rest of its folder, and press **H** on the
keepers. Hearts are still there next time, and your files are never modified by
hearting them.

## Features

- Photos, camera RAW and video in one window, with a thumbnail strip
- Hearts that persist, and follow files you rename or move
- Show only hearted files, or put them first
- Sort by name, date taken, date modified, size or type
- Copy or move all hearted files in a folder somewhere else
- Zoom, pan, fullscreen, and video playback with seeking

**Formats** include JPG, HEIC/HEIF, PNG, GIF, WebP, AVIF, JPEG XL, TIFF, SVG and
PSD; RAW from Sony, Canon, Nikon, Fuji and others; and MP4, MOV, MKV, WebM, AVI
and more.

## Install

You need desktop Linux on a 64-bit Intel or AMD machine with glibc 2.34 or newer
(Ubuntu 22.04 has that, for example). It was built and tested on Ubuntu 24.04;
other releases and distributions are untested. macOS and Windows are not
supported.

1. Install the system packages (Ubuntu / Debian names):

       sudo apt install git libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxkbcommon-x11-0 libimage-exiftool-perl

2. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).

3. Download and install Heartview:

       git clone https://github.com/glyiker/heartview.git
       cd heartview
       ./install.sh

Keep the `heartview` folder: the app runs from it. Python packages go into a
private environment inside it, so nothing system-wide changes.

## Use

Run `heartview`, or `heartview <file or folder>`. In your file manager,
right-click a photo or video → **Open With** → **Heartview**.

| Key | Action |
| --- | --- |
| ← → (PgUp, PgDn, Home, End) | Move through the folder |
| H or ↑ | Heart / unheart |
| G | Show only hearted |
| F / Esc | Fullscreen |
| Space | Play / pause |
| Shift + ← → | Skip 5 s in a video |
| M | Mute |
| Scroll, + −, 0, double click | Zoom, fit, 100% |
| Ctrl+O / Ctrl+Q | Open / quit |

### Default viewer

To open photos and videos with Heartview by double-clicking:

    xdg-mime default heartview.desktop $(grep ^MimeType= ~/.local/share/applications/heartview.desktop | cut -d= -f2- | tr ';' ' ') image/x-sony-arw

Installing alone can also make it the default for file types that had no default
explicitly chosen.

## Your hearts

They are stored in `~/.local/share/heartview/hearts.db`, not in your photo
folders, so they work on read-only drives. Back up that file to keep them.
A renamed or moved file gets its heart back when you open its new folder.

## Update and uninstall

Update:

    git pull && ./install.sh

Uninstall (then delete the `heartview` folder):

    rm ~/.local/bin/heartview ~/.local/share/applications/heartview.desktop ~/.local/share/icons/hicolor/scalable/apps/heartview.svg

## A note on untrusted files

Like any media viewer, Heartview parses complex files with third-party libraries
and does not sandbox them. Be careful with files from people you don't trust.

## License

MIT, see [LICENSE](LICENSE). Dependencies keep their own licenses; note that
PyQt6 is GPL v3, which applies if you distribute it bundled with this code.
