# Install progress banner (Draft)
 
Base: v27.1.5. The builder version remains 27.1.5 on this draft;
bump to 27.1.6 only as part of a separately approved release.

- Four milestone percentages are phase indicators, not byte-level estimates.
- AppUpgrade embeds the optional ASCII Python 2.6/2.7/3-compatible ctypes
  renderer (inspired by PAPA-H recover/AppUpgrade); no additional SD artifact,
  Qt package or Python dependency. The existing 23 payload checks stay intact.
- Atomic status updates under the existing entry lock; background renderer
  never controls the installer. Missing Python, X11 or malformed status is
  nonfatal. State removal or parent exit closes the overlay.
- Green requires the runner's current staging receipt, exit 0, successful
  trigger retirement, SD read-only restoration and sync. Red also covers
  incomplete cleanup. Existing 60/600/20-second hold and End log unchanged.
- A mapped AppCamera WM_CLASS on the X11 tree suppresses rendering and
  unmaps the banner at the next 100 ms poll (plus X server scheduling).
  Unknown/query-error visibility is treated conservatively; no camera
  guarantee for a non-X11/hardware-overlay surface.

## Xvfb evidence

Actual isolated Debian Xvfb :99 -screen 0 1280x720x24, Python 3, libX11:
 
| State | Screenshot |
| --- | --- |
| 10% | [run](install-progress-screenshots/01-run-10.png) |
| 45% | [run](install-progress-screenshots/02-run-45.png) |
| 90% | [run](install-progress-screenshots/03-run-90.png) |
| 100% | [ok, countdown](install-progress-screenshots/04-ok-100.png) |
| failure | [red](install-progress-screenshots/05-fail.png) |
| mapped AppCamera | [banner unmapped](install-progress-screenshots/06-camera-hidden.png) |

All six captures visually reviewed. The dummy camera WM_CLASS was set to
AppCamera, mapped, then unmapped: banner visibility returned after camera
unmap; removing status ended the renderer cleanly. Synthetic state writes
used a private temporary directory, no physical SD or vehicle was touched.

## Not verified

Vehicle MeeGo Python 2.x runtime, actual AppCamera identity/timing including
hardware camera surfaces, actual AppSettings update window z-order, and
vehicle installation are NOT validated by Xvfb. This remains a Draft PR;
no release or tag, no real-car installation recommendation.
