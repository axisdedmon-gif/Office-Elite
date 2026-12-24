#!/data/data/com.termux/files/usr/bin/bash
# Sets up everything on GitHub from Termux: sign-in, signing key, repository, first build, download.
# Safe to run again: it picks up where it stopped and never replaces an existing key.
set -uo pipefail
cd "$(dirname "$0")" || exit 1
REPO=${REPO:-Office-Elite}
OLD=office-elite-android                               # what the first setup called it
ABOUT="Office Elite™ by Dedmon Technologies: documents, spreadsheets, presentations, images and PDF for Windows, Linux and Android"
V=v$(cat VERSION)
KEYS=$HOME/office-elite-key
LOG=/sdcard/Download/office-elite-build-log.txt
B=$'\e[1m' N=$'\e[0m' G=$'\e[32m' R=$'\e[31m'
step() { printf '\n%s%s%s\n' "$B" "$*" "$N"; }
ok() { printf '%s  ok%s  %s\n' "$G" "$N" "$*"; }
die() { printf '\n%s%s%s\n' "$R" "$*" "$N"; exit 1; }
ask() { local a; read -r -p "$1 " a </dev/tty; printf '%s' "$a"; }

step "1. Tools"
need=()
command -v git >/dev/null || need+=(git)
command -v gh >/dev/null || need+=(gh)
command -v keytool >/dev/null || need+=(openjdk-17)
if [ ${#need[@]} -gt 0 ]; then
    command -v pkg >/dev/null || die "Install these first: ${need[*]}"
    pkg install -y "${need[@]}" || die "Termux could not install ${need[*]}. Run 'pkg update' and then this again."
fi
[ -w /sdcard/Download ] || { command -v termux-setup-storage >/dev/null && termux-setup-storage && sleep 5; }
ok "git, gh and keytool are here"

step "2. GitHub sign-in"
if ! gh auth status -h github.com >/dev/null 2>&1; then
    echo "  A code appears next. Press Enter, sign in on the page that opens, and type the code there."
    gh auth login -h github.com -p https -w -s workflow </dev/tty || die "The sign-in did not finish. Run this again."
fi
if ! gh auth status -h github.com 2>&1 | grep -q "workflow"; then
    echo "  GitHub asks once more, for permission to add the build steps."
    gh auth refresh -h github.com -s workflow </dev/tty || die "Without that permission GitHub refuses the build steps. Run this again."
fi
ME=$(gh api user -q .login) || die "GitHub did not answer. Check the connection and run this again."
gh auth setup-git -h github.com
ok "signed in as $ME"

step "3. Signing key"
mkdir -p "$KEYS"; chmod 700 "$KEYS"
JKS=$KEYS/office-elite.jks PW=$KEYS/password.txt ALIAS=$KEYS/alias.txt KP=$KEYS/key-password.txt
if [ ! -s "$JKS" ]; then
    found=()
    while IFS= read -r f; do found+=("$f"); done < <(find "$HOME" /sdcard -maxdepth 5 \( -iname '*.jks' -o -iname '*.keystore' -o -iname '*.p12' -o -iname '*.pfx' \) \
        ! -path '*/.android/debug.keystore' ! -path '*/usr/*' 2>/dev/null)
    pick=n
    if [ ${#found[@]} -gt 0 ]; then
        echo "  These key files are on this phone:"
        for i in "${!found[@]}"; do printf '   %d) %s\n' $((i + 1)) "${found[$i]}"; done
        pick=$(ask "  Type a number to use that key, or n to make a new one:")
    else
        echo "  There is no signing key on this phone yet, so one is made now."
    fi
    if [[ $pick =~ ^[0-9]+$ ]] && [ "$pick" -ge 1 ] && [ "$pick" -le ${#found[@]} ]; then
        f=${found[$((pick - 1))]}
        while :; do
            read -r -s -p "  Password of that key (nothing shows while you type; just Enter to make a new key instead): " p </dev/tty; echo
            [ -n "$p" ] || { pick=n; break; }
            a=$(KSPW=$p keytool -list -keystore "$f" -storepass:env KSPW 2>/dev/null | grep -i 'PrivateKeyEntry' | head -1 | cut -d, -f1)
            [ -n "$a" ] && break
            echo "  That password does not open it. Try again."
        done
        if [ "$pick" != n ]; then
            k=$p
            while ! KSPW=$p KPW=$k keytool -certreq -keystore "$f" -storepass:env KSPW -keypass:env KPW -alias "$a" >/dev/null 2>&1; do
                read -r -s -p "  The key inside has a password of its own. Type it: " k </dev/tty; echo
            done
            cp "$f" "$JKS"; printf '%s' "$p" > "$PW"; printf '%s' "$k" > "$KP"; printf '%s' "$a" > "$ALIAS"
        fi
    else
        pick=n
    fi
    if [ "$pick" = n ]; then
        p=$(head -c 200 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | cut -c1-28)
        KSPW=$p keytool -genkeypair -keystore "$JKS" -storetype PKCS12 -storepass:env KSPW -keypass:env KSPW -alias officeelite -keyalg RSA -keysize 4096 -validity 12000 \
            -dname "CN=Dedmon Technologies, O=Dedmon Technologies" >/dev/null 2>&1 || die "The key could not be made."
        printf '%s' "$p" > "$PW"; printf '%s' "$p" > "$KP"; printf officeelite > "$ALIAS"
    fi
    chmod 600 "$KEYS"/*
fi
KSPW=$(cat "$PW") keytool -list -keystore "$JKS" -storepass:env KSPW -alias "$(cat "$ALIAS")" >/dev/null 2>&1 || die "The key in $KEYS does not open with the password beside it."
ok "key: $JKS"
echo "  ${B}Keep a copy of the folder $KEYS somewhere safe.${N} Updates only install over the old app when they are signed with this same key."

step "4. Repository"
if ! gh repo view "$ME/$REPO" >/dev/null 2>&1 && gh repo view "$ME/$OLD" >/dev/null 2>&1; then
    gh repo rename "$REPO" -R "$ME/$OLD" --yes >/dev/null || die "GitHub did not rename the repository."
    ok "renamed $OLD to $REPO; old links keep working"
fi
if ! gh repo view "$ME/$REPO" >/dev/null 2>&1; then
    v=$(ask "  Should everyone be able to download the app and see its code? (y = public, n = only you)")
    case $v in [Yy]*) v=--public ;; *) v=--private ;; esac
    gh repo create "$ME/$REPO" $v >/dev/null || die "GitHub did not create the repository."
fi
gh repo edit "$ME/$REPO" --description "$ABOUT" >/dev/null 2>&1
base64 "$JKS" | tr -d '\n' | gh secret set KEYSTORE_BASE64 -R "$ME/$REPO" >/dev/null || die "The key could not be stored in the repository's secrets."
gh secret set KEYSTORE_PASSWORD -R "$ME/$REPO" < "$PW" >/dev/null || die "The key's password could not be stored."
gh secret set KEY_PASSWORD -R "$ME/$REPO" < "$KP" >/dev/null || die "The key's password could not be stored."
gh secret set KEY_ALIAS -R "$ME/$REPO" < "$ALIAS" >/dev/null || die "The key's name could not be stored."
ok "https://github.com/$ME/$REPO, with the key in its secrets"

step "5. Upload"
git config --global --get-all safe.directory 2>/dev/null | grep -qxF "$PWD" || git config --global --add safe.directory "$PWD"
[ -d .git ] || git init -q -b main
git config user.name "$ME"
git config user.email "$(gh api user -q .id)+$ME@users.noreply.github.com"
git remote remove origin 2>/dev/null
git remote add origin "https://github.com/$ME/$REPO.git"
git fetch -q origin main 2>/dev/null
# a freshly unpacked folder carries on from what is already on GitHub, as long as that is this program
if ! git rev-parse -q --verify HEAD >/dev/null && git cat-file -e origin/main:app/office_elite/phone.py 2>/dev/null; then git reset -q --soft origin/main; fi
git add -A
git diff --cached --quiet || git commit -q -m "Office Elite $(cat VERSION)"
before=$(gh run list -R "$ME/$REPO" -w android.yml -L 1 --json databaseId -q '.[0].databaseId' 2>/dev/null)
git fetch -q origin main 2>/dev/null
if [ "$(git rev-parse HEAD)" = "$(git rev-parse -q --verify origin/main)" ]; then
    gh workflow run android.yml -R "$ME/$REPO" >/dev/null || die "The build could not be started."
else
    git push -q -u origin main || die "The upload was refused. If the repository already had other files in it, run this with another name: REPO=Office-Elite-Suite bash setup.sh"
fi
ok "uploaded"

step "6. Windows and Linux downloads"
gh release view "$V" -R "$ME/$REPO" >/dev/null 2>&1 || gh release create "$V" -R "$ME/$REPO" --target main --title "Office Elite $(cat VERSION)" --notes-file docs/release.md --latest >/dev/null \
    || echo "  The release page could not be made yet; the build makes it."
for k in Windows Linux; do
    if gh release view "$V" -R "$ME/$REPO" --json assets -q '.assets[].name' 2>/dev/null | grep -qx "Office-Elite-$k.zip"; then
        ok "$k is already there"; continue
    fi
    f=$(ls -t /sdcard/Download/Office-Elite-[0-9]*"$k"*.zip /sdcard/Download/Office-Elite-"$k"*.zip 2>/dev/null | head -1)
    if [ -z "$f" ]; then
        missing="${missing:-} $k"; echo "  Office-Elite-$(cat VERSION)-$k.zip is not in Downloads. Save it there from the chat and run this again."; continue
    fi
    t=$(mktemp -d); ln -s "$f" "$t/Office-Elite-$k.zip"
    echo "  Uploading $k ($(du -hL "$f" | cut -f1)). On a phone connection this takes a few minutes."
    gh release upload "$V" "$t/Office-Elite-$k.zip" -R "$ME/$REPO" --clobber >/dev/null && ok "$k is on the release page" || { missing="${missing:-} $k"; echo "  The upload of $k broke off. Run this again to retry."; }
    unlink "$t/Office-Elite-$k.zip"; rmdir "$t"
done

step "7. Android build (GitHub does this; about 15 to 25 minutes)"
command -v termux-wake-lock >/dev/null && termux-wake-lock
id=
for _ in $(seq 40); do
    id=$(gh run list -R "$ME/$REPO" -w android.yml -L 1 --json databaseId -q '.[0].databaseId' 2>/dev/null)
    [ -n "$id" ] && [ "$id" != "$before" ] && break
    id=; sleep 3
done
[ -n "$id" ] || die "The build did not show up. Look at https://github.com/$ME/$REPO/actions"
echo "  You can close this; the build goes on. Watch it at https://github.com/$ME/$REPO/actions"
while :; do
    s=$(gh run view "$id" -R "$ME/$REPO" --json status,conclusion,jobs -q '.status + " " + .conclusion + "|" + ([.jobs[] | "\(.name): \(if .conclusion == "" then .status else .conclusion end)"] | join(", "))' 2>/dev/null) || { sleep 15; continue; }
    w=$(stty size </dev/tty 2>/dev/null | cut -d' ' -f2); case $w in ''|0|*[!0-9]*) w=50 ;; esac
    t=${s#*|}; t=${t//in_progress/working}; t=${t//success/ok}; t=${t//Build /}; t=${t//Try it on Android /test }; t=${t//Publish the APK/publish}
    printf '\r\e[K  %s' "$(printf '%s' "$t" | cut -c1-$((w - 4)))"
    case $s in completed*) echo; break ;; esac
    sleep 15
done
command -v termux-wake-unlock >/dev/null && termux-wake-unlock
if [[ $s != "completed success"* ]]; then
    gh run view "$id" -R "$ME/$REPO" --log-failed > "$LOG" 2>&1
    die "The build did not finish. What went wrong is in Download/office-elite-build-log.txt"
fi
ok "built, tried on test phones, and signed"

step "8. Your app"
gh release download "$V" -R "$ME/$REPO" -p 'Office-Elite-Android.apk' -D /sdcard/Download --clobber || die "Download it from https://github.com/$ME/$REPO/releases"
ok "Download/Office-Elite-Android.apk"
echo "  Your page: https://github.com/$ME/$REPO"
[ -z "${missing:-}" ] || echo "  ${B}Still missing on it:$missing.${N} Save the zip to Downloads and run this again."
command -v termux-open >/dev/null && termux-open /sdcard/Download/Office-Elite-Android.apk
