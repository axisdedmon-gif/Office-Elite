# Office Elite™ for Android

Documents, spreadsheets, presentations, images and PDF in one app, by Dedmon Technologies.
It is the same program as on Windows and Linux, with the same windows, menus and file formats.

**[Download the APK](../../releases/latest/download/Office-Elite-Android.apk)** (64-bit ARM phones and tablets, Android 8 or newer)

Open the file on the phone. Android asks once to allow installing apps from your browser or file manager.
At the first start the app unpacks itself, which needs about 330 MB of free space.

## With your fingers

| Do this | and it |
|---|---|
| Tap | clicks |
| Drag | scrolls; draws with a drawing tool, moves something already selected |
| Hold, then let go | opens the right-click menu |
| Hold, then drag | selects text or cells |
| Two fingers | zoom and pan |
| Turn the phone | more room for the toolbar and the live previews |

A mouse and a keyboard work too. *Scan* uses the camera, *Print* uses Android's printing.
Files are saved in the phone's own Documents and Downloads. The app has no internet permission.

## Build it

Every push to `main` builds the app, tries it on two Android versions, signs it and publishes a release.
`setup.sh` does the whole setup from Termux. The signing key lives in the repository's secrets:
`KEYSTORE_BASE64`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, `KEY_PASSWORD`.

On an Ubuntu 24.04 PC with the Android SDK: `tools/build.sh aarch64 1.3.0 1 Office-Elite.apk`

| Folder | What is in it |
|---|---|
| `app` | Office Elite itself; `office_elite/phone.py` is everything that is only for phones |
| `android` | the Android app around it |
| `native` | the small display helper and the changes to the bundled display server |
| `tools` | the build |

## License

Office Elite is under the MIT License (`app/LICENSE`). The APK also contains free software under other licenses, listed with their
texts and sources inside the app's `licenses/PARTS.txt`. Poppler, which reads PDF pages, is under the GNU General Public License.
