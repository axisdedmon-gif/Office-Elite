# Building Office Elite

[Back to the main page](../README.md)

| Folder | What is in it |
|---|---|
| `app` | Office Elite itself, in Python with GTK; `office_elite/phone.py` is everything that is only for phones |
| `android` | the Android app around it |
| `native` | the small display helper and the changes to the bundled display server |
| `tools` | the Android build |

Every push to `main` builds the Android app, tries it on Android test phones, signs it and puts it in the release named after `VERSION`.
The signing key lives in the repository's secrets: `KEYSTORE_BASE64`, `KEYSTORE_PASSWORD`, `KEY_ALIAS`, `KEY_PASSWORD`.
`setup.sh` does the whole setup from Termux and adds the Windows and Linux downloads to the release.

On an Ubuntu 24.04 PC with the Android SDK: `tools/build.sh aarch64 1.3.0 1 Office-Elite.apk`
(the packages it needs are listed as `PARTS` in `.github/workflows/android.yml`).
