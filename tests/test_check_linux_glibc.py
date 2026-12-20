import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import check_linux_glibc


SAMPLE_READELF_OK = """
Version symbols section '.gnu.version' contains 10 entries:
  000:   0 (*local*)       2 (GLIBC_2.2.5)   3 (GLIBC_2.34)

Version needs section '.gnu.version_r' contains 2 entries:
  0x0000: Version: 1  File: libc.so.6  Cnt: 3
  0x0010:   Name: GLIBC_2.34  Flags: none  Version: 4
  0x0020:   Name: GLIBC_2.2.5  Flags: none  Version: 3
  0x0030:   Name: GLIBC_2.35  Flags: none  Version: 2
"""

SAMPLE_READELF_TOO_NEW = """
Version definition section '.gnu.version_d' contains 1 entry:
  0x0000: Rev: 1  Flags: BASE  Index: 1  Cnt: 1  Name: libexample.so

Version needs section '.gnu.version_r' contains 1 entry:
  0x0000: Version: 1  File: libc.so.6  Cnt: 2
  0x0010:   Name: GLIBC_2.38  Flags: none  Version: 3
  0x0020:   Name: GLIBC_2.43  Flags: none  Version: 2
"""


class CheckLinuxGlibcTests(unittest.TestCase):
    def test_extract_glibc_versions_only_reads_version_needs_section(self):
        versions = check_linux_glibc.extract_glibc_versions_from_readelf(SAMPLE_READELF_OK)
        self.assertEqual(versions, [(2, 2, 5), (2, 34), (2, 35)])

    def test_extract_glibc_versions_detects_newer_glibc(self):
        versions = check_linux_glibc.extract_glibc_versions_from_readelf(SAMPLE_READELF_TOO_NEW)
        self.assertEqual(versions, [(2, 38), (2, 43)])

    def test_check_paths_detects_violations_and_ignores_non_elf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_bin = root / "ok.so"
            bad_bin = root / "internal" / "libstdc++.so.6"
            bad_bin.parent.mkdir(parents=True, exist_ok=True)
            txt_file = root / "readme.txt"

            ok_bin.write_bytes(b"\x7fELF" + b"\x00" * 16)
            bad_bin.write_bytes(b"\x7fELF" + b"\x00" * 16)
            txt_file.write_text("not an elf", encoding="utf-8")

            def fake_inspect(path: Path):
                if path.name == "ok.so":
                    return [(2, 17), (2, 35)]
                return [(2, 34), (2, 38)]

            with mock.patch.object(
                check_linux_glibc, "inspect_elf_glibc_versions", side_effect=fake_inspect
            ):
                count, highest, violations = check_linux_glibc.check_paths([root], (2, 35))

            self.assertEqual(count, 2)
            self.assertEqual(highest, (2, 38))
            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0][0].name, "libstdc++.so.6")
            self.assertEqual(violations[0][1], (2, 38))

    def test_main_returns_zero_when_all_within_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_path = Path(tmp) / "autovisor-backend"
            bin_path.write_bytes(b"\x7fELF" + b"\x00" * 16)
            with mock.patch.object(
                check_linux_glibc,
                "inspect_elf_glibc_versions",
                return_value=[(2, 17), (2, 35)],
            ):
                code = check_linux_glibc.main(["--max-glibc", "2.35", str(bin_path)])
            self.assertEqual(code, 0)

    def test_main_returns_nonzero_when_violation_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_path = Path(tmp) / "libglib-2.0.so.0"
            bin_path.write_bytes(b"\x7fELF" + b"\x00" * 16)
            with mock.patch.object(
                check_linux_glibc,
                "inspect_elf_glibc_versions",
                return_value=[(2, 34), (2, 43)],
            ):
                code = check_linux_glibc.main(["--max-glibc", "2.35", str(bin_path)])
            self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
