#!/usr/bin/env python
"""租户过滤的静态回归防线（AST 扫描，不执行代码、不连库）。

要解决的问题：租户隔离目前靠「每个作者每次都写对 WHERE」，而 RLS 只是兜底。
277 个接口、132 张表还在增长，漏一行 `tenant_id` 就是一次越权，而代码评审
看不出来——这种正确性必须由机器守住。

判定规则（对 `backend/app/services` 与 `backend/app/api/routes`）：
  1. `select(<租户模型>)`：语句内出现 `tenant_id` 视为安全；
  2. `session.get(<租户模型>, pk)`：按主键直取，天然绕过过滤，必须显式声明；
  3. 不满足 1/2 的，需要在所在函数、语句上一行或语句同一行写
     `# tenant-scoped-by: <为什么安全>`。

为什么允许「声明」而不强制改成 helper：
「先按租户取父对象、再按外键查子表」是安全且常见的写法，改写成通用 helper
反而会藏起真正的过滤点。要求的是**把它显式写出来**——评审时看得见、CI 拦得住新增。

用法：
    python scripts/check_tenant_filters.py            # 报告 + 与基线比对，有新增即退出码 1
    python scripts/check_tenant_filters.py --report   # 只报告，不判失败
    python scripts/check_tenant_filters.py --update-baseline   # 把当前结果写回基线

基线文件 `scripts/tenant_filter_baseline.json` 记录**已复核过**的调用点及其理由。
新增代码一律进不了基线，除非有人显式跑 --update-baseline 并解释原因——这就是棘轮。
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
MODELS_DIR = BACKEND / "app" / "models"
SCAN_DIRS = (BACKEND / "app" / "services", BACKEND / "app" / "api" / "routes")
BASELINE = Path(__file__).resolve().parent / "tenant_filter_baseline.json"
ANNOTATION = "tenant-scoped-by:"


def tenant_models() -> set[str]:
    """有 tenant_id 列的模型类名。没有这一列的（如 Tenant 本身）不在隔离范围内。"""

    names: set[str] = set()
    for path in MODELS_DIR.glob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            has_tenant = any(
                isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.target.id == "tenant_id"
                for stmt in node.body
            )
            if has_tenant:
                names.add(node.name)
    return names


def _model_names(node: ast.Call) -> list[str]:
    out = []
    for arg in node.args:
        if isinstance(arg, ast.Name):
            out.append(arg.id)
    return out


class _Scanner(ast.NodeVisitor):
    def __init__(self, path: Path, source: str, models: set[str], tree: ast.AST) -> None:
        self.path = path
        self.lines = source.splitlines()
        self.models = models
        self.function = "<module>"
        self.func_lines: set[int] = set()
        self.findings: list[dict] = []
        # 预先把所有语句的区间排好，定位「最近的语句」时不必每次重走整棵树
        self.statements = sorted(
            (
                (stmt.lineno, stmt.end_lineno or stmt.lineno, stmt)
                for stmt in ast.walk(tree)
                if isinstance(stmt, ast.stmt)
            ),
            key=lambda item: item[0],
        )

    # 记录当前所在函数，便于定位与打标签
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        previous, previous_lines = self.function, self.func_lines
        self.function = node.name
        self.func_lines = set(range(node.lineno, (node.end_lineno or node.lineno) + 1))
        self.generic_visit(node)
        self.function, self.func_lines = previous, previous_lines

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        kind = None
        if isinstance(node.func, ast.Name) and node.func.id == "select":
            kind = "select"
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            kind = "pk-get"

        if kind:
            for model in _model_names(node):
                if model in self.models:
                    self._record(node, model, kind)
        self.generic_visit(node)

    def _record(self, node: ast.Call, model: str, kind: str) -> None:
        stmt = self._statement_of(node)
        start = stmt.lineno if stmt else node.lineno
        end = (stmt.end_lineno if stmt else node.lineno) or node.lineno
        body = "\n".join(self.lines[start - 1 : end])

        if "tenant_id" in body:
            return  # 语句里已经带租户条件

        # 条件用变量拼装（如 `.where(*conditions)`）：条件本身不在语句里，
        # 退一步看整个函数体内是否出现 tenant_id。这条规则只对带星号参数的语句生效，
        # 不影响「语句内必须写清楚」的默认要求。
        if "*" in body and "tenant_id" in "\n".join(
            self.lines[line - 1] for line in sorted(self.func_lines)
        ):
            return

        # 「取到再校验」：session.get(X, id) 之后紧跟 `row.tenant_id != 当前租户` 的写法。
        # 它同样是安全的，只是过滤不在语句内。只看后面紧邻的 4 行——再远就说明
        # 校验与取数已经脱节，应该改写成带条件的查询。
        if kind == "pk-get":
            tail = "\n".join(self.lines[end : end + 4])
            if "tenant_id" in tail:
                return

        if self._annotated(node, start):
            return

        self.findings.append(
            {
                "file": self.path.relative_to(ROOT).as_posix(),
                "line": node.lineno,
                "function": self.function,
                "model": model,
                "kind": kind,
            }
        )

    def _annotated(self, node: ast.Call, stmt_start: int) -> bool:
        """语句同一行、上一行，或所在函数定义行/其上一行有声明都算。"""

        # 允许声明在语句前 3 行内：多行注释块的最后一行往往不是标记所在行
        candidates = {node.lineno, stmt_start, stmt_start - 1, stmt_start - 2, stmt_start - 3}
        # 函数定义行的声明
        for line in self.func_lines:
            text = self.lines[line - 1] if line - 1 < len(self.lines) else ""
            if ANNOTATION in text and "def " in text:
                return True
        for line in candidates:
            if 1 <= line <= len(self.lines) and ANNOTATION in self.lines[line - 1]:
                return True
        return False

    def _statement_of(self, node: ast.AST) -> ast.stmt | None:
        """用行号回溯最近的外层语句（ast 不提供 parent 指针）。"""

        best: ast.stmt | None = None
        for start, end, stmt in self.statements:
            if start > node.lineno:
                break
            if start <= node.lineno <= end and (best is None or start >= best.lineno):
                best = stmt
        return best


def scan() -> list[dict]:
    models = tenant_models()
    findings: list[dict] = []
    for directory in SCAN_DIRS:
        for path in sorted(directory.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            try:
                tree = ast.parse(source)
            except SyntaxError as exc:
                print(f"[SKIP] {path}: {exc}")
                continue
            scanner = _Scanner(path, source, models, tree)
            scanner.visit(tree)
            findings.extend(scanner.findings)
    return findings


def key(item: dict) -> str:
    return f"{item['file']}::{item['function']}::{item['model']}::{item['kind']}"


def main() -> int:
    parser = argparse.ArgumentParser(description="租户过滤静态检查")
    parser.add_argument("--report", action="store_true", help="只报告，不因新增而失败")
    parser.add_argument("--update-baseline", action="store_true", help="把当前结果写回基线")
    args = parser.parse_args()

    findings = scan()
    baseline: dict[str, str] = {}
    if BASELINE.is_file():
        baseline = json.loads(BASELINE.read_text(encoding="utf-8")).get("entries", {})

    if args.update_baseline:
        entries = dict(baseline)
        for item in findings:
            entries.setdefault(key(item), "待复核：新增后由作者说明为何安全")
        payload = {
            "_comment": (
                "已复核的租户过滤声明点。新增条目必须给出理由；"
                "check_tenant_filters.py 只允许基线内的调用点缺少 tenant_id。"
            ),
            "entries": entries,
        }
        BASELINE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"基线已更新：{len(entries)} 条")
        return 0

    new = [item for item in findings if key(item) not in baseline]
    stale = [k for k in baseline if k not in {key(item) for item in findings}]

    print(f"扫描范围：services + api/routes")
    print(f"缺少显式租户过滤的调用点：{len(findings)}（基线内 {len(findings) - len(new)}，新增 {len(new)}）")
    if findings:
        print()
        for item in findings:
            mark = "NEW " if item in new else "    "
            print(f"{mark} {item['file']}:{item['line']}  {item['function']}  {item['model']}  {item['kind']}")
    if stale:
        print()
        print(f"基线中已失效的条目 {len(stale)} 条（调用点已删除或已加过滤，可清理）：")
        for entry in stale[:10]:
            print(f"     {entry}")

    if new and not args.report:
        print()
        print("失败：新增调用点缺少显式租户过滤。")
        print("处理方式（三选一）：")
        print("  1) 查询里带上 tenant_id 条件；")
        print("  2) 先按租户取父对象再按外键查子表，并在语句或函数上写 # tenant-scoped-by: 理由；")
        print("  3) 用 repositories/base.py 的 tenant_scope / tenant_get。")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
