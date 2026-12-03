#!/data/data/com.termux/files/usr/bin/bash
# ---------------------------------------------------------------------------
# XGPT standalone capsule — reproducible APK build (no Android SDK download).
#
# Why a hand-rolled pipeline: dl.google.com (the Android SDK/AGP host) is not
# reachable from this device, so the Android Gradle Plugin cannot provision
# build-tools. Every tool we need is already installed from Termux:
#   aapt, dx, zipalign, apksigner, javac/keytool (OpenJDK 21)
# plus two local inputs:
#   - android.jar  (Robolectric android-all: 53k framework classes)
#   - framework-res.apk read from the device itself (resources.arsc)
#
# Output: android/app/build/outputs/xgpt.apk  (zipaligned + debug-signed)
# ---------------------------------------------------------------------------
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/app/src/main"
BUILD="$HERE/app/build"
OUT="$BUILD/outputs"
WORK="$BUILD/work"

SDK="${XGPT_ANDROID_SDK:-/data/data/com.termux/files/usr/tmp/opencode/android-sdk}"
ANDROID_JAR="$SDK/platforms/android-35/android.jar"
FRAMEWORK_RES="${XGPT_FRAMEWORK_RES:-/system/framework/framework-res.apk}"
KEYSTORE="$BUILD/debug.keystore"

step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die()  { printf 'BUILD FAILED: %s\n' "$*" >&2; exit 1; }

for tool in aapt dx javac keytool zipalign apksigner; do
  command -v "$tool" >/dev/null 2>&1 || die "missing tool: $tool"
done
[ -f "$ANDROID_JAR" ]   || die "android.jar not found at $ANDROID_JAR (set XGPT_ANDROID_SDK)"
[ -f "$FRAMEWORK_RES" ] || die "framework-res.apk not found at $FRAMEWORK_RES"

rm -rf "$WORK"
mkdir -p "$WORK" "$OUT"

step "1/7  aapt: package manifest + resources + assets"
aapt package -f \
  -M "$SRC/AndroidManifest.xml" \
  -S "$SRC/res" \
  -A "$SRC/assets" \
  -I "$FRAMEWORK_RES" \
  -F "$WORK/base.apk"

step "2/7  javac: compile MainActivity against android.jar (Java 8 bytecode)"
mkdir -p "$WORK/classes"
javac --release 8 -Xlint:-options \
  -classpath "$ANDROID_JAR" \
  -d "$WORK/classes" \
  $(find "$SRC/java" -name '*.java')

step "3/7  dx: dex the compiled classes"
dx --dex --output="$WORK/classes.dex" "$WORK/classes"

step "4/7  aapt: add classes.dex into the APK (as classes.dex at the root)"
# aapt keeps the file's own name: run it from inside $WORK so the entry is
# exactly "classes.dex" — a full path would make the runtime unable to load it.
(cd "$WORK" && aapt add base.apk classes.dex >/dev/null)

step "5/7  zipalign"
zipalign -f -p 4 "$WORK/base.apk" "$WORK/aligned.apk"

step "6/7  sign (local debug key, generated once)"
if [ ! -f "$KEYSTORE" ]; then
  keytool -genkeypair -keystore "$KEYSTORE" \
    -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass android -keypass android \
    -dname "CN=XGPT Debug, O=XGPT, C=IR" >/dev/null 2>&1
fi
apksigner sign \
  --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
  --out "$OUT/xgpt.apk" "$WORK/aligned.apk"

step "7/7  verify"
apksigner verify --print-certs "$OUT/xgpt.apk" >/dev/null
aapt dump badging "$OUT/xgpt.apk" | grep -E "package:|application-label:|sdkVersion:|targetSdkVersion:|launchable-activity:" || true

printf '\nAPK: %s (%s bytes)\n' "$OUT/xgpt.apk" "$(wc -c < "$OUT/xgpt.apk")"
printf 'BUILD OK\n'
