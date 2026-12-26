#!/usr/bin/env bash
# 把仓库里的文本文件从 CRLF 归一化为 LF。
#
# 为什么需要：Windows 上 core.autocrlf=true，用 Windows 编辑器/补丁工具改过的
# 文件会写成 CRLF。这类文件在 WSL 或 Linux 上执行时报
#   scripts/deploy_engine.sh: line 80: syntax error near unexpected token `$'{\r''
# 报错位置在函数体里，很容易被当成语法错误去改代码。
#
# 用法：bash scripts/fix_eol.sh [--check] [--quiet]
#   --check  只报告，不修改；有 CRLF 时退出码 1
#   --quiet  仅输出结论
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CHECK=0
QUIET=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    --quiet) QUIET=1 ;;
    *) echo "未知参数：$arg" >&2; exit 2 ;;
  esac
done

# 只处理这些扩展名：其余（图片、字体、数据库）按二进制对待。
PATTERNS=('*.sh' '*.py' '*.mjs' '*.js' '*.ts' '*.vue' '*.yml' '*.yaml' '*.json'
          '*.sql' '*.conf' '*.template' 'Dockerfile' '*.Dockerfile' '*.md' '*.txt' '*.example')

hits=0
fixed=0
while IFS= read -r -d '' f; do
  # 跳过依赖与产物目录：它们不是交付内容，改了也没意义
  case "$f" in
    */node_modules/*|*/.venv/*|*/dist/*|*/tmp/*|*/.git/*) continue ;;
  esac
  if head -c 200000 "$f" 2>/dev/null | grep -qU $'\r'; then
    hits=$((hits + 1))
    if [ "$CHECK" -eq 0 ]; then
      if sed -i 's/\r$//' "$f" 2>/dev/null; then
        fixed=$((fixed + 1))
        [ "$QUIET" -eq 1 ] || echo "[FIX] $f"
      else
        echo "[FAIL] 无法写入：$f" >&2
      fi
    elif [ "$QUIET" -eq 0 ]; then
      echo "[CRLF] $f"
    fi
  fi
done < <(find "$ROOT" -type f \( $(printf -- '-name %q -o ' "${PATTERNS[@]}" | sed 's/ -o $//') \) -print0 2>/dev/null)

if [ "$CHECK" -eq 1 ]; then
  if [ "$hits" -eq 0 ]; then
    [ "$QUIET" -eq 1 ] || echo "[OK] 没有 CRLF 文件"
    exit 0
  fi
  echo "[FAIL] $hits 个文件含 CRLF；运行 bash scripts/fix_eol.sh 修复" >&2
  exit 1
fi

if [ "$hits" -eq 0 ]; then
  [ "$QUIET" -eq 1 ] || echo "[OK] 没有需要修复的文件"
else
  echo "[OK] 归一化 $fixed/$hits 个文件（CRLF→LF）"
fi
