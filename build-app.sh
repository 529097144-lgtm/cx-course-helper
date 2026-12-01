#!/bin/sh
set -eu

resources=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
python_bin="$1"
build="$HOME/Library/Application Support/CXHelper/build"
out="$HOME/Applications"
mkdir -p "$build" "$out"

if ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
    printf '%s\n' '打包需要 Xcode Command Line Tools。先在终端运行 xcode-select --install。' >&2
    exit 1
fi

if [ -e "$out/CXHelper Light.app" ]; then
    printf '%s\n' "已存在 $out/CXHelper Light.app。请先移走该文件，再打包。" >&2
    exit 1
fi

"$python_bin" -m venv "$build/venv"
py="$build/venv/bin/python"
"$py" -m pip install 'pyinstaller==6.22.3'

target=$(/usr/bin/uname -m)
if /usr/bin/lipo -verify_arch arm64 x86_64 "$python_bin" 2>/dev/null; then
    target=universal2
fi

cd "$build"
"$py" -m PyInstaller --noconfirm --clean --windowed --onedir --name "CXHelper Light" \
    --distpath "$build/dist" --target-arch "$target" \
    --osx-bundle-identifier com.cxhelper.desktop.v2.light \
    --icon "$resources/CXHelper.icns" --add-data "$resources/VERSION:." \
    --add-data "$resources/mac_ocr.js:." \
    "$resources/desktop.py"

/usr/bin/codesign --verify --deep --strict "$build/dist/CXHelper Light.app"
/usr/bin/ditto "$build/dist/CXHelper Light.app" "$out/CXHelper Light.app"
printf '\n%s\n' "已生成：$out/CXHelper Light.app"
/usr/bin/open -R "$out/CXHelper Light.app"
