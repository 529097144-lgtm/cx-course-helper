#!/bin/sh
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -f "$here/desktop.py" ]; then
    resources="$here"
else
    resources="$here/CXHelper Light.app/Contents/Resources"
fi

if [ "$(/usr/bin/uname -s)" != Darwin ]; then
    printf '%s\n' '请在 macOS 上运行 CXHelper。' >&2
    exit 1
fi

machine=$(/usr/bin/uname -m)
bundled="$resources/runtime/$machine"
export TCL_LIBRARY="$bundled/lib/tcl9.0"
export TK_LIBRARY="$bundled/lib/tk9.0"
python_bin="$bundled/bin/python3.13"
if [ -n "${CXHELPER_PYTHON:-}" ]; then
    python_bin="$CXHELPER_PYTHON"
    unset TCL_LIBRARY TK_LIBRARY
fi

if [ "${1:-}" = "--build-app" ] && \
    [ -x /Library/Frameworks/Python.framework/Versions/Current/bin/python3 ] && \
    [ -z "${CXHELPER_PYTHON:-}" ]; then
    python_bin=/Library/Frameworks/Python.framework/Versions/Current/bin/python3
    unset TCL_LIBRARY TK_LIBRARY
fi

if [ ! -x "$python_bin" ]; then
    printf '%s\n' '找不到 Python 运行环境，请用 macOS 自带的解压工具重新解压。' >&2
    /usr/bin/osascript -e 'display alert "CXHelper 启动失败" message "未找到随应用附带的运行环境。请用 macOS 自带的解压工具重新解压压缩包。"'
    exit 1
fi

if [ "${1:-}" = "--build-app" ]; then
    exec "$resources/build-app.sh" "$python_bin"
fi

if [ -t 2 ]; then
    exec "$python_bin" -E -B -s "$resources/desktop.py"
fi

log_dir="$HOME/Library/Logs/CXHelper"
/bin/mkdir -p "$log_dir"
if ! "$python_bin" -E -B -s "$resources/desktop.py" >>"$log_dir/launch.log" 2>&1; then
    /usr/bin/osascript -e 'display alert "CXHelper 启动失败" message "请尝试运行压缩包中的「启动 CXHelper.command」。启动日志位于 ~/Library/Logs/CXHelper/launch.log。"'
    exit 1
fi
