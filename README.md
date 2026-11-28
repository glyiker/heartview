# Heartview

Photo and video viewer with persistent hearts.

    heartview [file or folder]

In Files: right-click a photo or video → Open With → Heartview.

| Key | Action |
| --- | --- |
| ← → (PgUp, PgDn, Home, End) | Move through the folder |
| H or ↑ | Heart / unheart |
| G | Show only hearted |
| F / Esc | Fullscreen |
| Space | Play / pause |
| Shift + ← → | Skip 5 s in a video |
| M | Mute |
| scroll, + −, 0, double click | Zoom, fit, 100% |
| Ctrl+O / Ctrl+Q | Open / quit |

Hearts are stored in `~/.local/share/heartview/hearts.db` (back this up to keep
them). They follow files that are renamed or moved, once the new folder is opened.

## Install

Needs Linux, `/usr/bin/python3`, [uv](https://docs.astral.sh/uv/) and
`libxcb-cursor0`. `exiftool` is used for "Date taken" sorting.

    ./install.sh

This adds the `heartview` command, an app menu entry and "Open With" support.
To make it the default viewer:

    xdg-mime default heartview.desktop $(grep ^MimeType= ~/.local/share/applications/heartview.desktop | cut -d= -f2- | tr ';' ' ') image/x-sony-arw

Installing alone can also make it the default for types that had none pinned.

## License

MIT, see [LICENSE](LICENSE). Dependencies keep their own licenses; note that
PyQt6 is GPL v3, which applies if you distribute it bundled with this code.
