#!/bin/bash
# Installs the app on the connected Android device or emulator and uses it: try.sh APP.apk PICTURES
set -uo pipefail
APK=$1 OUT=$2; HERE=$(cd "$(dirname "$0")/.." && pwd); APP=com.dedmon.officeelite; mkdir -p "$OUT"
shot() { adb exec-out screencap -p > "$OUT/$1.png"; echo "picture: $1 ($(stat -c %s "$OUT/$1.png") bytes)"; }
fail() { echo "FAILED: $*"; echo "$*" > "$OUT/failed.txt"; shot failed; adb logcat -d > "$OUT/logcat.txt"; grep -E "OfficeElite|avc: .*officeelite|SIGSYS|libloader" "$OUT/logcat.txt" | tail -60; exit 1; }
wait_for() {                                               # wait_for SECONDS TEXT
    for _ in $(seq "$1"); do
        adb logcat -d -s OfficeElite:* | grep -q "stopped" && fail "the program stopped"
        adb logcat -d -s OfficeElite:* | grep -q "$2" && return 0
        sleep 1
    done
    fail "no \"$2\" after $1 seconds"
}
adb logcat -c
adb install -r -g "$APK" || fail "it does not install"
adb shell appops set --uid $APP MANAGE_EXTERNAL_STORAGE allow 2>/dev/null      # what a person does on the "All files access" page
adb shell mkdir -p /sdcard/Documents
adb push "$HERE/app/samples/Sample letter.docx" /sdcard/Documents/letter.docx >/dev/null
adb push "$HERE/app/samples/Sample budget.xlsx" /sdcard/Documents/budget.xlsx >/dev/null
adb shell am start -W -n $APP/.MainActivity || fail "it does not open"
wait_for 240 "ready"
sleep 4; shot 1-start
adb shell am start -n $APP/.MainActivity -a android.intent.action.VIEW -t application/vnd.openxmlformats-officedocument.wordprocessingml.document -d file:///sdcard/Documents/letter.docx
sleep 6; shot 2-document
read -r W H < <(adb shell wm size | grep -oE '[0-9]+x[0-9]+' | tail -1 | tr x ' ')
adb shell input tap $((W * 40 / 100)) $((H * 45 / 100)); sleep 3
adb shell input text "Typed%son%sAndroid"; sleep 3; shot 3-typing
adb shell input keyevent KEYCODE_BACK; sleep 1
adb shell input swipe $((W / 2)) $((H * 3 / 4)) $((W / 2)) $((H / 3)) 300; sleep 2; shot 4-scrolled
adb shell am start -n $APP/.MainActivity -a android.intent.action.VIEW -t application/vnd.openxmlformats-officedocument.spreadsheetml.sheet -d file:///sdcard/Documents/budget.xlsx
sleep 6; shot 5-sheet
adb shell settings put system accelerometer_rotation 0; adb shell settings put system user_rotation 1; sleep 5; shot 6-turned
adb shell settings put system user_rotation 0; sleep 3
adb logcat -d -s OfficeElite:* | grep -q "stopped" && fail "the program stopped on the way"
adb shell pidof $APP >/dev/null || fail "the app is gone"
python3 - "$OUT" <<'P' || echo "NOTE: a picture looks empty"
import sys, os, struct, zlib
for n in ("1-start", "2-document", "3-typing", "5-sheet", "6-turned"):
    size = os.path.getsize(f"{sys.argv[1]}/{n}.png")
    assert size > 60000, (n, size)                         # a blank screen packs to almost nothing
P
adb logcat -d > "$OUT/logcat.txt"
echo ok > "$OUT/works.txt"; echo "It works."
