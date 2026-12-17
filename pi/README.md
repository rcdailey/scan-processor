# Scanner Pi

Pressing the scan button on a Fujitsu ScanSnap iX500 (USB, `04c5:132b`) attached to a Raspberry Pi
scans every sheet in the feeder into one image-only PDF in `/srv/scans/inbox/`, and `scan-upload`
sends it to the scan processor. The Pi only scans and wraps the scanner's JPEGs into a PDF.
Show-through removal, cropping, straightening, blank-page removal, OCR, splitting, and filing happen
in the processor.

The files in this directory are installed by the processor: each time a new processor build starts,
it compares the version installed on the Pi with its own and installs this directory over SSH when
they differ (see [Bootstrap](#bootstrap)).

## Pieces

| Path                                       | Role                                                            |
| ------------------------------------------ | --------------------------------------------------------------- |
| `/etc/scanbd/scanbd.conf`                  | `scanbd` polls the button and runs `scan-to-inbox` on a press   |
| `/usr/local/bin/scan-to-inbox`             | Scans, assembles the PDF with `img2pdf`, delivers it            |
| `/usr/local/bin/scan-upload`               | Uploads each PDF in the inbox; deletes it once confirmed        |
| `/etc/systemd/system/scan-upload.path`     | Runs `scan-upload` when a PDF lands in the inbox                |
| `/etc/systemd/system/scan-upload.timer`    | Reruns `scan-upload` every minute, for uploads that failed      |
| `/etc/scan-to-inbox/upload.env`            | Processor upload URL and token, written by the processor        |
| `/usr/local/sbin/scan-pi-install`          | Installs this directory; the processor's only command on the Pi |
| `/usr/local/bin/scan-jpeg`                 | Minimal SANE frontend that saves the scanner's JPEG per page    |
| `/usr/local/src/scan-jpeg/scan-jpeg.c`     | Source of `scan-jpeg` (`scan-jpeg.c` here)                      |
| `/opt/sane-jpeg`                           | sane-backends 1.3.1 built from source with fujitsu JPEG enabled |
| `/srv/scans/{work,inbox,failed}`           | In-progress pages, PDFs to upload, scans kept on failure        |

`scanbd` runs scripts as `saned` with a PATH that excludes `/usr/local/bin`, so scripts it runs use
absolute paths. `scanbd` itself uses the stock Debian backends from `/etc/scanbd`; only
`scan-to-inbox` uses `/opt/sane-jpeg` (through `SANE_CONFIG_DIR` and the rpath in `scan-jpeg`). Stop
`scanbd` before scanning by hand, because it holds the scanner.

## Scan settings

Color, 300 dpi, duplex, `overscan=On`, `page-width=221.121` (full feeder width), `page-height=360`
(longest page kept, US legal; longer receipts are cut off), `ald=yes`, `buffermode=On`,
`prepick=On`, `compression=JPEG`. Driver image processing (`swcrop`, `swskip`, `swdeskew`) stays
off: it runs on the Pi between sheets and makes the feeder pause.

The scanner detects each sheet's length (`ald`). It cannot detect width over this driver (no `awd`
or `hwdeskewcrop` option for the iX500), so pages are full width and get cropped downstream. Sheets
of different sizes can share one batch.

## Why the custom build: the pause between sheets

Without `ald`, the scanner runs the full `page-height` (360 mm) for every sheet. After a letter
sheet (279 mm) leaves, it keeps scanning about 65 mm of nothing before feeding the next sheet, which
looks like a 1 to 2 second pause. With `ald=yes` the scanner ends each page at the sheet's bottom
edge (letter comes out 3480 px, 295 mm with overscan) and feeds continuously.

Evidence from 2026-12-10 (3 letter sheets, duplex, per-command timing logs):

| Run | Settings                                    | Total  |
| --- | ------------------------------------------- | ------ |
| A   | current settings without `ald`              | 8.43 s |
| B   | A plus `ald=yes` (no visible pause)         | 7.47 s |
| C   | A at 150 dpi                                | 8.38 s |
| D   | A with driver default buffering and prepick | 7.95 s |
| E   | A front side only                           | 8.39 s |

Resolution and data size made no difference. With `ald`, a sheet takes about 2.1 s, which matches
Fujitsu's rating of 25 sheets per minute for A4 at 150 to 300 dpi. ScanSnap Home on the Mac also
scans 300 dpi color JPEG.

`ald` needs a frontend that accepts pages of unknown length. Debian's `scanimage` 1.3.1 breaks on
them: for JPEG it writes the header with height -1 and fails with "Maximum supported image dimension
is 65500 pixels", saving nothing. PNG is broken the same way; TIFF and PNM work but are uncompressed
(about 27 MB per page side), and writing that to the SD card between sheets risks bringing the pause
back. So `scan-jpeg` takes the scanner's own JPEG instead, which needs the fujitsu backend built
with JPEG support (upstream compiles it out because `SANE_FRAME_JPEG` is not part of the SANE
standard).

## When to go back to stock

The `scanimage` bug is fixed on sane-backends master by Filip Brunvand, merged 2026-12-10 in branch
`scanimage_must_buffer_fixes` (commits `e0e54681`, `57056803`, `9033c490`). It is not in any release
yet; 1.4.0 (2025-05-24) predates it.

Once Debian's `sane-utils` ships a release that contains those commits:

1. Switch `scan-to-inbox` to stock `scanimage` with `SANE_CONFIG_DIR=/etc/scanbd` and
   `--ald=yes --format=jpeg --batch=...`, keeping the other settings above.
2. Test one batch of mixed-length sheets, checking that pages are delivered at their own length.
3. Delete `/opt/sane-jpeg`, `/usr/local/bin/scan-jpeg`, `/usr/local/src/scan-jpeg`, and the build
   directory, then remove the build packages
   (`build-essential pkg-config libusb-1.0-0-dev libsane-dev`).

Until then, `/opt/sane-jpeg` gets no Debian updates.

## Rebuilding

```sh
cd ~/build/sane-backends-1.3.1   # tarball from the GitLab 1.3.1 release, sha256 checked
./configure --prefix=/opt/sane-jpeg BACKENDS=fujitsu CPPFLAGS=-DSANE_FRAME_JPEG=0x0B \
  --disable-locking --without-snmp --without-avahi --without-v4l --without-gphoto2 \
  --without-libcurl --without-poppler-glib
make -j4 && sudo make install
gcc -O2 -Wall -Wextra -o scan-jpeg /usr/local/src/scan-jpeg/scan-jpeg.c \
  -I/opt/sane-jpeg/include -L/opt/sane-jpeg/lib -Wl,-rpath,/opt/sane-jpeg/lib -lsane
sudo install -m 0755 scan-jpeg /usr/local/bin/scan-jpeg
```

## Ruled out

- USB transfer, Pi-side JPEG encoding, and larger USB reads: no effect on the pause.
- `thde/ix500` and `stapelberg/scan2drive` (Go USB drivers): same one-sheet-at-a-time command
  sequence as SANE, A4 height only in `thde/ix500`, little maintenance.
- `scansnack` and ScanSnap Home over Wi-Fi: the scanner stays on USB.

## Open follow-ups

- Upstream doc: `doc/sane-fujitsu.man` does not document `--ald`. A short note that without it the
  scanner runs the full page height per sheet would have saved this investigation.

## Bootstrap

On a fresh Raspberry Pi OS Lite install with the scanner build above in place, and `scanbd` pointing
at `/usr/local/bin/scan-to-inbox` (the `script` of its scan action):

1. Create the scan folders: `sudo install -d -g scanner -m 2775 /srv/scans/{work,inbox,failed}`.

2. Create the deploy login: `sudo useradd --system --create-home --shell /bin/sh scan-deploy`.

3. Allow it the installer and nothing else, in `/etc/sudoers.d/scan-deploy`:

   ```txt
   scan-deploy ALL=(root) NOPASSWD: /usr/local/sbin/scan-pi-install version, /usr/local/sbin/scan-pi-install install
   ```

4. Add the processor's public key to `~scan-deploy/.ssh/authorized_keys`, limited to the installer:

   ```txt
   restrict,command="sudo /usr/local/sbin/scan-pi-install \"$SSH_ORIGINAL_COMMAND\"" ssh-ed25519 AAAA...
   ```

5. Copy `install` to `/usr/local/sbin/scan-pi-install` (mode 0755). The processor installs
   everything else, including newer copies of the installer, the next time it starts.
