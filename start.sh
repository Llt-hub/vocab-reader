#!/usr/bin/env bash
# vocab-reader 启动器（macOS / Linux）。
# 用法：bash start.sh        —— 起界面
#       bash start.sh check  —— 只体检
#       bash start.sh cli --words "..."  —— 只跑命令行
set -e
cd "$(dirname "$0")"

# 优先挑够新的解释器；3.11 是下限（用到标准库 tomllib）
for candidate in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    exec "$candidate" tools/bootstrap.py "$@"
  fi
done

echo "没找到 Python。先装一个 3.11 或更新的版本："
echo "  macOS:  brew install python@3.13   或去 https://www.python.org/downloads/"
echo "  Ubuntu/Debian:  sudo apt install python3"
exit 1