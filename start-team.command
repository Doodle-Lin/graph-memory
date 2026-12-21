#!/bin/zsh
# Finder opens .command files in Terminal, sometimes with only the system Python.
cd "${0:A:h}" || exit 1
for py in "${commands[python3]}" /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  [[ -x "$py" ]] || continue
  if "$py" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    echo 'Graph Memory · 项目与团队工作台（本机运行）'
    echo '请保留此窗口。按 Control + C 停止工作台。'
    exec "$py" -B scripts/team/server.py --team-only "$@"
  fi
done
echo '需要 Python 3.10 或更新版本。请从 https://www.python.org/downloads/macos/ 安装后重试。'
[[ -t 0 ]] && read -r '?按回车键退出。'
exit 1
