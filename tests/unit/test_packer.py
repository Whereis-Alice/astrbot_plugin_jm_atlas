"""
打包器测试

测试 core/packer.py 中的 JMPacker 类和 PackResult 数据类。
"""

import binascii
import struct
import zipfile
import zlib
from pathlib import Path

import pytest


def _write_solid_png(path: Path, color: tuple[int, int, int], size: int = 8) -> None:
    """写一个不依赖 Pillow 的小型 RGB PNG，供 PDF 测试使用。"""

    raw = b"".join(b"\x00" + bytes(color) * size for _ in range(size))

    def chunk(kind: bytes, data: bytes) -> bytes:
        checksum = binascii.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)

    payload = b"\x89PNG\r\n\x1a\n"
    payload += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
    payload += chunk(b"IDAT", zlib.compress(raw))
    payload += chunk(b"IEND", b"")
    path.write_bytes(payload)


def _fitz_or_skip():
    """PyMuPDF 是 PDF 测试的运行时依赖，未安装时跳过相关测试。"""

    return pytest.importorskip("fitz")


class TestPackResult:
    """PackResult 数据类测试"""

    def test_pack_result_success(self):
        """测试成功的打包结果"""
        from core.packer import PackResult

        result = PackResult(
            success=True,
            output_path=Path("/some/path/output.zip"),
            format="zip",
            encrypted=False,
        )
        assert result.success is True
        assert result.format == "zip"
        assert result.encrypted is False
        assert result.error_message is None

    def test_pack_result_failure(self):
        """测试失败的打包结果"""
        from core.packer import PackResult

        result = PackResult(
            success=False,
            output_path=None,
            format="pdf",
            encrypted=False,
            error_message="源目录不存在",
        )
        assert result.success is False
        assert result.output_path is None
        assert result.error_message == "源目录不存在"


class TestJMPackerInit:
    """JMPacker 初始化测试"""

    def test_default_init(self):
        """测试默认初始化"""
        from core.packer import JMPacker

        packer = JMPacker()
        assert packer.pack_format == "zip"
        assert packer.password == ""

    def test_custom_init(self):
        """测试自定义初始化"""
        from core.packer import JMPacker

        packer = JMPacker(pack_format="PDF", password="secret")
        assert packer.pack_format == "pdf"  # 应转为小写
        assert packer.password == "secret"


class TestJMPackerZip:
    """JMPacker ZIP 打包测试"""

    def test_pack_zip_success(self, temp_dir):
        """测试 ZIP 打包成功"""
        from core.packer import JMPacker

        # 创建源目录和测试文件
        source_dir = temp_dir / "source"
        source_dir.mkdir()
        (source_dir / "test1.jpg").write_bytes(b"fake image 1")
        (source_dir / "test2.jpg").write_bytes(b"fake image 2")

        packer = JMPacker(pack_format="zip")
        result = packer.pack(source_dir, "test_output", temp_dir)

        assert result.success is True
        assert result.format == "zip"
        assert result.output_path is not None
        assert result.output_path.exists()
        assert result.output_path.suffix == ".zip"

        # 验证 ZIP 内容
        with zipfile.ZipFile(result.output_path, "r") as zf:
            names = zf.namelist()
            assert "test1.jpg" in names
            assert "test2.jpg" in names

    def test_pack_zip_nested_directory(self, temp_dir):
        """测试嵌套目录的 ZIP 打包"""
        from core.packer import JMPacker

        # 创建嵌套目录
        source_dir = temp_dir / "source"
        sub_dir = source_dir / "chapter1"
        sub_dir.mkdir(parents=True)
        (sub_dir / "page1.jpg").write_bytes(b"fake image")

        packer = JMPacker(pack_format="zip")
        result = packer.pack(source_dir, "nested_output", temp_dir)

        assert result.success is True
        with zipfile.ZipFile(result.output_path, "r") as zf:
            names = zf.namelist()
            # 检查包含子目录路径
            assert any("chapter1" in name for name in names)


class TestJMPackerErrors:
    """JMPacker 错误处理测试"""

    def test_pack_nonexistent_source(self, temp_dir):
        """测试源目录不存在"""
        from core.packer import JMPacker

        packer = JMPacker()
        result = packer.pack(temp_dir / "nonexistent", "output")

        assert result.success is False
        assert "不存在" in result.error_message

    def test_pack_unsupported_format(self, temp_dir):
        """测试不支持的格式"""
        from core.packer import JMPacker

        source_dir = temp_dir / "source"
        source_dir.mkdir()

        packer = JMPacker(pack_format="rar")
        result = packer.pack(source_dir, "output")

        assert result.success is False
        assert "不支持" in result.error_message


class TestJMPackerNone:
    """JMPacker none 格式测试"""

    def test_pack_none_format(self, temp_dir):
        """测试 none 格式直接返回源目录"""
        from core.packer import JMPacker

        source_dir = temp_dir / "source"
        source_dir.mkdir()

        packer = JMPacker(pack_format="none")
        result = packer.pack(source_dir, "output")

        assert result.success is True
        assert result.format == "none"
        assert result.output_path == source_dir
        assert result.encrypted is False


class TestJMPackerCleanup:
    """JMPacker cleanup 静态方法测试"""

    def test_cleanup_file(self, temp_dir):
        """测试清理文件"""
        from core.packer import JMPacker

        test_file = temp_dir / "test.txt"
        test_file.write_text("test content")
        assert test_file.exists()

        result = JMPacker.cleanup(test_file)
        assert result is True
        assert not test_file.exists()

    def test_cleanup_directory(self, temp_dir):
        """测试清理目录"""
        from core.packer import JMPacker

        test_dir = temp_dir / "test_dir"
        test_dir.mkdir()
        (test_dir / "file.txt").write_text("content")
        assert test_dir.exists()

        result = JMPacker.cleanup(test_dir)
        assert result is True
        assert not test_dir.exists()

    def test_cleanup_nonexistent(self, temp_dir):
        """测试清理不存在的路径"""
        from core.packer import JMPacker

        nonexistent = temp_dir / "nonexistent"
        result = JMPacker.cleanup(nonexistent)
        # cleanup 方法逻辑：如果 is_dir() 和 is_file() 都为 False，
        # 则不执行任何删除操作，但也不会抛出异常，因此返回 True
        assert result is True


class TestZipEncryptionFailClosed:
    """请求加密但 pyzipper 不可用时应失败关闭，而非产出未加密 ZIP"""

    def test_password_without_pyzipper_fails_closed(self, temp_dir, monkeypatch):
        import core.packer as packer_mod
        from core.packer import JMPacker

        monkeypatch.setattr(packer_mod, "PYZIPPER_AVAILABLE", False)

        src = temp_dir / "imgs"
        src.mkdir()
        (src / "001.jpg").write_bytes(b"x")

        result = JMPacker(pack_format="zip", password="secret").pack(src, "album")

        assert result.success is False
        assert result.encrypted is False
        assert "pyzipper" in (result.error_message or "")
        # 不应产出任何 zip 文件
        assert not list(temp_dir.glob("*.zip"))

    def test_no_password_without_pyzipper_ok(self, temp_dir, monkeypatch):
        import core.packer as packer_mod
        from core.packer import JMPacker

        monkeypatch.setattr(packer_mod, "PYZIPPER_AVAILABLE", False)

        src = temp_dir / "imgs2"
        src.mkdir()
        (src / "001.jpg").write_bytes(b"x")

        result = JMPacker(pack_format="zip", password="").pack(src, "album2")

        assert result.success is True
        assert result.encrypted is False


class TestJMPackerPdf:
    """使用自建纯色图片和真实 PyMuPDF 验证 PDF 交付结果。"""

    def test_pdf_pages_follow_natural_chapter_and_page_order(self, tmp_path):
        fitz = _fitz_or_skip()
        from core.packer import JMPacker, validate_pdf

        source = tmp_path / "source"
        pages = [
            ("10/1.png", (255, 0, 255)),
            ("1/10.png", (0, 0, 255)),
            ("2/1.png", (255, 255, 0)),
            ("1/2.png", (0, 255, 0)),
            ("1/1.png", (255, 0, 0)),
        ]
        for relative, color in pages:
            image = source / relative
            image.parent.mkdir(parents=True, exist_ok=True)
            _write_solid_png(image, color)

        result = JMPacker("pdf").pack(source, "ordered", tmp_path)

        assert result.success
        assert result.output_path == tmp_path / "ordered.pdf"
        assert validate_pdf(result.output_path) == (True, "")
        with fitz.open(result.output_path) as document:
            actual_colors = [page.get_pixmap().pixel(0, 0) for page in document]
        assert actual_colors == [
            (255, 0, 0),
            (0, 255, 0),
            (0, 0, 255),
            (255, 255, 0),
            (255, 0, 255),
        ]

    def test_corrupt_image_rejects_entire_pdf_without_partial_output(self, tmp_path):
        _fitz_or_skip()
        from core.packer import JMPacker

        source = tmp_path / "source"
        source.mkdir()
        _write_solid_png(source / "1.png", (255, 0, 0))
        (source / "2.png").write_bytes(b"not a readable image")
        _write_solid_png(source / "3.png", (0, 0, 255))

        result = JMPacker("pdf").pack(source, "incomplete", tmp_path)

        assert result.success is False
        assert result.output_path is None
        assert "1 张图片" in result.error_message
        assert "不完整" in result.error_message
        assert not (tmp_path / "incomplete.pdf").exists()

    def test_empty_source_does_not_produce_pdf(self, tmp_path):
        _fitz_or_skip()
        from core.packer import JMPacker

        source = tmp_path / "empty"
        source.mkdir()
        (source / "notes.txt").write_text("no images", encoding="utf-8")

        result = JMPacker("pdf").pack(source, "empty", tmp_path)

        assert result.success is False
        assert result.output_path is None
        assert "未找到图片" in result.error_message
        assert not (tmp_path / "empty.pdf").exists()

    @pytest.mark.parametrize("password", ["", "correct-horse"])
    def test_plain_and_encrypted_output_validate(self, tmp_path, password):
        fitz = _fitz_or_skip()
        from core.packer import JMPacker, validate_pdf

        source = tmp_path / "source"
        source.mkdir()
        _write_solid_png(source / "1.png", (25, 50, 75))

        result = JMPacker("pdf", password=password).pack(source, "album", tmp_path)

        assert result.success
        assert result.encrypted is bool(password)
        assert validate_pdf(result.output_path, password=password) == (True, "")
        with fitz.open(result.output_path) as document:
            assert bool(document.needs_pass) is bool(password)
            if password:
                assert document.authenticate(password)
            assert document.page_count == 1

        if password:
            for rejected_password in ["", "wrong-password"]:
                valid, error = validate_pdf(
                    result.output_path, password=rejected_password
                )
                assert valid is False
                assert "密码" in error


class TestValidatePdf:
    @pytest.mark.parametrize(
        "content,error_fragment",
        [
            (None, "不存在"),
            (b"%PDF-1.7", "过小"),
            (b"not a pdf" * 10, "文件头"),
            (b"%PDF-1.7\n" + b"truncated object\n" * 5, "无法读取"),
        ],
    )
    def test_missing_or_incomplete_pdf_is_rejected(
        self, tmp_path, content, error_fragment
    ):
        _fitz_or_skip()
        from core.packer import validate_pdf

        output = tmp_path / "invalid.pdf"
        if content is not None:
            output.write_bytes(content)

        valid, error = validate_pdf(output)

        assert valid is False
        assert error_fragment in error
