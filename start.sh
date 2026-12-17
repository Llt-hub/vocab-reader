#!/usr/bin/env bash
# vocab-reader 启动器（macOS / Linux）。
# 用法：bash start.sh        —— 起界面
#       bash start.sh check  —— 只体检
#       bash start.sh cli --words "..."  —— 只跑命令行
set -e

# 只用 shell 内建跳到脚本目录。真机上 PATH 可能连 dirname 都没有
# （在「什么都没有」的机器上测过：调 dirname 会多一行 command not found）
here=${0%/*}
if [ "$here" = "$0" ]; then
  here=.
fi
cd "$here"

# 优先挑够新的解释器；3.10 是下限，3.10 上由 bootstrap 补装 tomli 顶上 tomllib
for candidate in python3.13 python3.12 python3.11 python3.10 python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    exec "$candidate" tools/bootstrap.py "$@"
  fi
done

echo "没找到 Python。先装一个 3.10 或更新的版本："
echo "  Ubuntu/Debian:  sudo apt install python3"
echo "                  （22.04 自带的就是 3.10，够用；要更新的版本用 deadsnakes 源）"
echo "  macOS:  brew install python@3.13   或 https://www.python.org/downloads/"
echo "  Windows:  https://www.python.org/downloads/  装的时候勾 Add python.exe to PATH"
exit 1
