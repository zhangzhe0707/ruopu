"""Tesseract OCR：真实引擎接入。

分工与理由：
- 渲染：PDF 页 → PNG 交给 poppler 的 `pdftoppm`。tesseract 只吃位图，PDF 必须先栅格化；
  Windows 侧有可用的原生二进制，WSL 侧没有（装 poppler 需要提权）。
- 识别：`tesseract`。可以直接调用本机二进制，也可以经 WSL 调用（`OCR_WSL_DISTRO`）。

把「渲染」和「识别」分开，缺哪一环都能报出精确原因（缺渲染器 / 缺引擎 / 缺语言包），
而不是笼统一句「OCR 失败」。

语言包：中文需要 `chi_sim`。系统 tessdata 通常没有写权限，训练数据放用户目录、
用 `--tessdata-dir` 指过去即可，无需提权；但该目录还必须包含 `configs/`，
否则 `hocr` 这类渲染器配置会被静默忽略（回落纯文本，拿不到置信度）。

环境变量：
  OCR_PROVIDER=tesseract        启用
  OCR_TESSERACT_BIN            默认 tesseract
  OCR_LANG                     默认 chi_sim+eng
  OCR_TESSDATA_DIR             绝对路径；WSL 模式下是 WSL 内路径
  OCR_WSL_DISTRO               留空表示直接调用本机二进制
  OCR_PDFTOPPM                 pdftoppm 可执行文件；缺省走 PATH
  OCR_DPI                      默认 200
  OCR_PSM                      默认 3（全自动分页）
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from app.core.config import load_env_files
from app.services import parsing
from app.services.doc import OcrProvider

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}

# hOCR 的行级结构与置信度：<span class='ocr_line' ... title='... x_wconf 92'>…</span>
WCONF_RE = re.compile(r"x_wconf\s+(\d+)")


class _HocrWords(HTMLParser):
    """按标签深度提取 ocrx_word 的文本与 x_wconf。

    两个坑都在真实输出里踩过：
    1. 不能用正则切 `ocr_line`——它内部还嵌套 `ocrx_word`，非贪婪匹配会在第一个
       `</span>` 处截断，中文每行只剩首字。
    2. `x_wconf` 只标在**词**上，行上没有。所以置信度取词级均值。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.words: list[tuple[str, int | None]] = []
        self._depth = 0
        self._word_at: int | None = None
        self._buffer: list[str] = []
        self._confidence: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "span":
            return
        self._depth += 1
        if self._word_at is not None:
            return
        attributes = dict(attrs)
        if "ocrx_word" not in (attributes.get("class") or "").split():
            return
        found = WCONF_RE.search(attributes.get("title") or "")
        self._word_at = self._depth
        self._buffer = []
        self._confidence = int(found.group(1)) if found else None

    def handle_endtag(self, tag: str) -> None:
        if tag != "span":
            return
        if self._word_at == self._depth:
            text = "".join(self._buffer).strip()
            if text:
                self.words.append((text, self._confidence))
            self._word_at = None
            self._buffer = []
            self._confidence = None
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if self._word_at is not None:
            self._buffer.append(data)


class OcrEngineError(parsing.UnsupportedDocument):
    """引擎或渲染环节不可用。

    继承 UnsupportedDocument 是为了让上层维持既有的 422 语义与失败落库行为；
    真正的区别在 message 里：说清是缺渲染器、缺引擎、缺语言包，还是识别失败。
    """


class TesseractOcr(OcrProvider):
    name = "tesseract"

    def __init__(self) -> None:
        # 读 load_env_files() 而不是 os.environ：配置写在 .env 里也要生效
        env = load_env_files()

        def value(name: str, default: str = "") -> str:
            return (env.get(name) or default).strip()

        self.distro = value("OCR_WSL_DISTRO")
        self.binary = value("OCR_TESSERACT_BIN", "tesseract")
        self.lang = value("OCR_LANG", "chi_sim+eng")
        self.tessdata = value("OCR_TESSDATA_DIR")
        self.psm = value("OCR_PSM", "3")
        self.dpi = value("OCR_DPI", "200")
        self.pdftoppm = value("OCR_PDFTOPPM") or (shutil.which("pdftoppm") or "")
        self._available: bool | None = None
        self._reason = ""

    # ---------------------------------------------------------------- 探测
    @property
    def available(self) -> bool:
        if self._available is None:
            try:
                self._available, self._reason = self._probe()
            except Exception as exc:  # 探测本身失败也算不可用，但不抛出
                self._available, self._reason = False, f"探测异常：{exc}"
        return self._available

    @property
    def unavailable_reason(self) -> str:
        _ = self.available
        return self._reason

    def _base(self, argv: list[str]) -> list[str]:
        if self.distro:
            return ["wsl", "-d", self.distro, "--", *argv]
        return argv

    def _probe(self) -> tuple[bool, str]:
        try:
            proc = subprocess.run(
                self._base([self.binary, "--version"]),
                capture_output=True,
                timeout=40,
            )
        except FileNotFoundError:
            return False, "找不到 tesseract 可执行文件"
        except subprocess.TimeoutExpired:
            return False, "tesseract 探测超时"
        if proc.returncode != 0:
            detail = (proc.stderr or b"").decode("utf-8", "replace").strip()[:160]
            return False, f"tesseract 不可执行：{detail or proc.returncode}"

        argv = [self.binary]
        if self.tessdata:
            argv += ["--tessdata-dir", self.tessdata]
        argv += ["--list-langs"]
        try:
            langs_proc = subprocess.run(self._base(argv), capture_output=True, timeout=40)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False, "读取语言列表失败"
        listed = set((langs_proc.stdout or b"").decode("utf-8", "replace").split())
        missing = [part for part in self.lang.split("+") if part and part not in listed]
        if missing:
            return False, f"缺少语言包：{'、'.join(missing)}（当前可用的：{'、'.join(sorted(listed)) or '无'}）"
        return True, ""

    # ---------------------------------------------------------------- 路径
    @staticmethod
    def _wsl_path(path: Path) -> str:
        text = str(path)
        if len(text) > 2 and text[1] == ":":
            return f"/mnt/{text[0].lower()}{text[2:].replace(chr(92), '/')}"
        return text.replace("\\", "/")

    # ---------------------------------------------------------------- 渲染
    def _render(self, pdf: Path, workdir: Path) -> list[Path]:
        if not self.pdftoppm:
            raise OcrEngineError(
                "缺少 PDF 渲染器 pdftoppm：请安装 poppler 并加入 PATH，或用 OCR_PDFTOPPM 指向可执行文件"
            )
        prefix = workdir / "page"
        proc = subprocess.run(
            [self.pdftoppm, "-r", self.dpi, "-png", str(pdf), str(prefix)],
            capture_output=True,
            timeout=300,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or b"").decode("utf-8", "replace").strip()[:200]
            raise OcrEngineError(f"PDF 页面渲染失败：{detail or proc.returncode}")
        pages = list(workdir.glob("page-*.png"))
        # 页数超过 9 时 pdftoppm 会补零，统一按数字后缀排序
        pages.sort(key=lambda item: int(item.stem.rsplit("-", 1)[-1]))
        return pages

    # ---------------------------------------------------------------- 识别
    def _run_renderer(self, image: Path, renderer: str) -> str:
        """用指定渲染器跑一次：txt 拿正文，hocr 拿词级置信度。"""

        target = self._wsl_path(image) if self.distro else str(image)
        argv = [self.binary]
        if self.tessdata:
            argv += ["--tessdata-dir", self.tessdata]
        argv += [target, "stdout", "-l", self.lang, "--psm", self.psm, renderer]
        proc = subprocess.run(self._base(argv), capture_output=True, timeout=300)
        if proc.returncode != 0:
            detail = (proc.stderr or b"").decode("utf-8", "replace").strip()[:200]
            raise OcrEngineError(f"tesseract 识别失败：{detail or proc.returncode}")
        return (proc.stdout or b"").decode("utf-8", "replace")

    def _ocr_page(self, image: Path) -> tuple[str, float]:
        # 正文用 txt 渲染器：它是 tesseract 自己的排版结果，中文断行与空格都正确；
        # hOCR 的词节点之间只有源文件空白，自己拼空格会给中文每字加一个空格。
        text = self._run_renderer(image, "txt").strip()
        try:
            confidence = self._mean_confidence(self._run_renderer(image, "hocr"))
        except OcrEngineError:
            # 正文已经拿到，只是拿不到置信度：如实记 0，不编造数值
            confidence = 0.0
        return text, confidence

    @staticmethod
    def _mean_confidence(document: str) -> float:
        if not document.strip():
            return 0.0
        parser = _HocrWords()
        parser.feed(document)
        parser.close()
        values = [conf for _, conf in parser.words if conf is not None]
        # hocr 配置缺失时会回落纯文本：此时没有词节点，只能记 0
        return round(sum(values) / len(values) / 100, 4) if values else 0.0

    # ---------------------------------------------------------------- 入口
    def extract(self, filename: str, data: bytes) -> list[dict]:
        if not data:
            raise OcrEngineError("文件为空，无法识别")
        suffix = Path(filename or "").suffix.lower()
        workdir = Path(tempfile.mkdtemp(prefix="ruopu-ocr-"))
        try:
            source = workdir / f"source{suffix or '.bin'}"
            source.write_bytes(data)
            if suffix == ".pdf":
                images = self._render(source, workdir)
                if not images:
                    raise OcrEngineError("PDF 没有可渲染的页面")
            elif suffix in IMAGE_SUFFIXES:
                images = [source]
            else:
                raise OcrEngineError(f"OCR 只处理 PDF 与位图，收到 {suffix or '未知类型'}")

            pages: list[dict] = []
            for index, image in enumerate(images, start=1):
                text, confidence = self._ocr_page(image)
                pages.append({"page": index, "text": text, "confidence": confidence})
            return pages
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
