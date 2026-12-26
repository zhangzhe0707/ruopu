"""FDE CLI 单测：只覆盖纯逻辑与命令行契约，不依赖 Docker。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI_DIR))

import fde  # noqa: E402


class RedactTest(unittest.TestCase):
    def test_masks_secret_values(self) -> None:
        text = "POSTGRES_PASSWORD=abc123\nLLM_API_KEY: sk-xyz\nJWT_SECRET=deadbeef"
        out = fde.redact(text)
        self.assertNotIn("abc123", out)
        self.assertNotIn("sk-xyz", out)
        self.assertNotIn("deadbeef", out)
        self.assertIn("POSTGRES_PASSWORD=***", out)

    def test_keeps_non_secret_lines(self) -> None:
        self.assertEqual(fde.redact("WEB_PORT=3000"), "WEB_PORT=3000")


class PlanParseTest(unittest.TestCase):
    SAMPLE = """Ruopu 部署计划（形态：private）

[1/6] preflight（预检）
      前置：Docker 守护进程可用
      产物：.env.deploy
      指纹：abc123456789  上次：done（指纹未变，resume 会跳过）
[2/6] artifacts（制品就绪）
      前置：预检通过
      产物：5 个应用镜像
      指纹：def987654321  上次：failed
"""

    def test_parses_stages(self) -> None:
        stages = fde.parse_plan(self.SAMPLE)
        self.assertEqual([s["stage"] for s in stages], ["preflight", "artifacts"])
        self.assertEqual(stages[0]["fingerprint"], "abc123456789")
        self.assertTrue(stages[0]["will_skip"])
        self.assertEqual(stages[1]["last_status"], "failed")
        self.assertFalse(stages[1]["will_skip"])
        self.assertEqual(stages[0]["preconditions"], "Docker 守护进程可用")


class RenderTest(unittest.TestCase):
    def test_placeholder_with_default(self) -> None:
        out, used = fde.render_text("A=${X:-1}\nB=${Y}\n", {"Y": "2"})
        self.assertEqual(out, "A=1\nB=2\n")
        self.assertEqual(sorted(used), ["X", "Y"])

    def test_secret_preview_is_masked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpl = Path(tmp) / "tpl"
            tpl.write_text("POSTGRES_PASSWORD=${POSTGRES_PASSWORD}\n", encoding="utf-8")
            out = Path(tmp) / "out"
            args = type("A", (), {
                "root": tmp, "template": str(tpl), "out": str(out), "env": None,
                "set": ["POSTGRES_PASSWORD=s3cret"], "project": None, "api": None, "token": None,
            })()
            data, code = fde.cmd_render(args)
            self.assertEqual(code, fde.EXIT_OK)
            self.assertEqual(data["preview"]["POSTGRES_PASSWORD"], "***")
            self.assertNotIn("s3cret", json.dumps(data, ensure_ascii=False))


class SmokeParseTest(unittest.TestCase):
    def test_parses_totals_and_items(self) -> None:
        text = (
            "[PASS] 租户端 HTTP 入口可用 — dialect=postgresql\n"
            "[FAIL] 对话经 DSH 运行时完成（真实模型） — channel=fallback\n"
            "[SKIP] 运营台登录 — 私有化形态不交付运营台\n"
            "\n总计 15 PASS / 1 FAIL / 1 SKIP（共 17 项）\n"
        )
        parsed = fde.parse_smoke(text)
        self.assertEqual(parsed["summary"], {"pass": 15, "fail": 1, "skip": 1})
        self.assertEqual([i["status"] for i in parsed["items"]], ["PASS", "FAIL", "SKIP"])


class PackageTest(unittest.TestCase):
    def test_manifest_and_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / "fde" / "state" / "runs" / "20260101T000000-1"
            (run_dir / "logs").mkdir(parents=True)
            (run_dir / "journal.jsonl").write_text('{"stage":"preflight"}\n', encoding="utf-8")
            (run_dir / "report.md").write_text("# report\n", encoding="utf-8")
            (run_dir / "logs" / "preflight.log").write_text("POSTGRES_PASSWORD=leak\n", encoding="utf-8")
            dest = root / "pkg"
            package = fde.build_package(run_dir, root, dest, {"code": "C-1"})
            manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["project"], "C-1")
            self.assertGreaterEqual(len(manifest["files"]), 3)
            sums = (dest / "SHA256SUMS").read_text(encoding="utf-8").strip().splitlines()
            self.assertTrue(any(line.endswith("manifest.json") for line in sums))
            for line in sums:
                digest, name = line.split("  ", 1)
                self.assertEqual(digest, fde.sha256_file(dest / name))
            self.assertEqual(package["manifest_sha256"], fde.sha256_file(dest / "manifest.json"))
            # 日志里出现的密钥必须已被打码
            self.assertNotIn("leak", (dest / "logs" / "preflight.log").read_text(encoding="utf-8"))


class CliContractTest(unittest.TestCase):
    CLI = str(CLI_DIR / "fde.py")

    def test_upgrade_flags_tolerate_missing_options(self) -> None:
        """upgrade 没有 --from/--resume/--rollback，取参数时不能抛 AttributeError。
        （第④场升级演练就栽在这里：CLI 直接退出 1，引擎根本没被调用。）"""
        args = type("A", (), {
            "mode": "private", "skip_build": True, "offline": False,
            "allow_stub": True, "version": "v2-test",
        })()
        flags = fde._deploy_flags(args)
        self.assertIn("--skip-build", flags)
        self.assertIn("--allow-stub", flags)
        self.assertFalse(any(flag.startswith(("--from", "--resume", "--rollback")) for flag in flags))

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, self.CLI, *args], capture_output=True, text=True)

    def test_help_for_every_command(self) -> None:
        for cmd in ("init", "plan", "preflight", "render", "deploy", "upgrade",
                    "accept", "eval", "guardrails", "report"):
            proc = self._run(cmd, "--help")
            self.assertEqual(proc.returncode, 0, f"{cmd} --help 失败：{proc.stderr[:200]}")
            self.assertIn("usage", proc.stdout.lower())

    def test_missing_command_exits_2_with_json(self) -> None:
        proc = self._run()
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], 2)

    def test_bad_set_flag_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpl = Path(tmp) / "t"
            tpl.write_text("A=${A:-1}\n", encoding="utf-8")
            proc = self._run("render", "--root", tmp, "--template", str(tpl),
                             "--out", str(Path(tmp) / "o"), "--set", "oops")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("K=V", json.loads(proc.stdout)["error"]["message"])


class EvalGateTest(unittest.TestCase):
    """门禁判定是纯函数，必须单独可测：判错了会直接放行不该交付的版本。"""

    THRESHOLDS = {"recall5": 0.8, "citation_precision": 0.8}

    def test_all_metrics_meet_threshold(self) -> None:
        gate = fde.eval_gate({"recall5": 0.9, "citation_precision": 0.85}, self.THRESHOLDS)
        self.assertTrue(gate["passed"])
        self.assertEqual(gate["failed"], [])

    def test_below_threshold_fails(self) -> None:
        gate = fde.eval_gate({"recall5": 0.79, "citation_precision": 0.9}, self.THRESHOLDS)
        self.assertFalse(gate["passed"])
        self.assertEqual([c["metric"] for c in gate["failed"]], ["recall5"])

    def test_regression_against_baseline_fails_even_above_threshold(self) -> None:
        # 0.95 掉到 0.82：绝对门槛过了，但属于明显退化，不能放行。
        gate = fde.eval_gate({"recall5": 0.82, "citation_precision": 0.9}, self.THRESHOLDS,
                             {"recall5": 0.95, "citation_precision": 0.9})
        self.assertFalse(gate["passed"])
        self.assertIn("下降", gate["failed"][0]["detail"])

    def test_small_dip_within_tolerance_passes(self) -> None:
        gate = fde.eval_gate({"recall5": 0.88, "citation_precision": 0.9}, self.THRESHOLDS,
                             {"recall5": 0.90, "citation_precision": 0.9})
        self.assertTrue(gate["passed"])

    def test_missing_metric_is_skipped_not_failed(self) -> None:
        # 纯检索口径没有 answer_accuracy：记 SKIP，并保留原因。
        gate = fde.eval_gate({"recall5": 0.9, "answer_accuracy": None},
                             {"recall5": 0.8, "answer_accuracy": 0.7})
        self.assertTrue(gate["passed"])
        skipped = [c for c in gate["checks"] if c["status"] == "SKIP"]
        self.assertEqual(skipped[0]["metric"], "answer_accuracy")

    def test_false_refusal_within_limit_passes(self) -> None:
        # 10 道正例里有 1 道被拒（10%）：正好在上限，算达标。
        check = fde.false_refusal_check(10, 1)
        self.assertEqual(check["status"], "PASS")
        self.assertEqual(check["actual"], 0.1)

    def test_false_refusal_over_limit_fails(self) -> None:
        # 开了拒答阈值却把正例题也拒了，是「该答的答不了」，必须拦住。
        check = fde.false_refusal_check(4, 1)
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("标定过高", check["detail"])

    def test_false_refusal_without_positives_is_not_judged(self) -> None:
        self.assertIsNone(fde.false_refusal_check(0, 0))


class InitSkeletonTest(unittest.TestCase):
    def test_init_writes_gates_requirement_and_change_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code = fde.cmd_init(type("A", (), {
                "dir": tmp, "code": "acme-01", "name": "Acme", "mode": "private",
                "token": "", "api": "", "force": False,
            })())
            self.assertEqual(code[1], 0)
            manifest = json.loads((Path(tmp) / "fde-project.json").read_text(encoding="utf-8"))
            self.assertFalse(manifest["gates"]["eval"]["enabled"])
            self.assertIn("answer_accuracy", manifest["gates"]["eval"]["min"])
            self.assertTrue((Path(tmp) / "requirement.md").exists())
            self.assertTrue((Path(tmp) / "change-log.md").exists())

    def test_init_keeps_existing_customer_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "requirement.md").write_text("客户已填写", encoding="utf-8")
            fde.cmd_init(type("A", (), {
                "dir": tmp, "code": "acme-02", "name": "", "mode": "private",
                "token": "", "api": "", "force": False,
            })())
            self.assertEqual((Path(tmp) / "requirement.md").read_text(encoding="utf-8"), "客户已填写")


if __name__ == "__main__":
    unittest.main(verbosity=2)
