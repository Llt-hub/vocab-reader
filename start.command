#!/usr/bin/env bash
# macOS 上双击运行（Finder 里双击 .command 会用「终端」打开并执行）。
# 真正的逻辑在 start.sh，这里只负责把终端留在原地，让你看得清报错。
cd "$(dirname "$0")"
bash start.sh "$@"
status=$?
if [ $status -ne 0 ]; then
  echo
  echo "启动没成功，上面是原因。按回车关闭窗口。"
  read -r _
fi
exit $status