"""ZIP imports for managed Skills and MCP packages."""

import base64
import io
import stat
import zipfile

from pathlib import Path
import tempfile
import unittest

import project_skills
from desk import Desk


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as result:
        for name, content in files.items():
            result.writestr(name, content)
    return base64.b64encode(stream.getvalue()).decode("ascii")


class ManagedZipImports(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.desk = Desk(self.root / "data")
        self.addCleanup(self.desk.close)

    def test_skill_zip_keeps_support_files_and_loads_them_for_agent(self):
        result = self.desk.call("skills", {
            "op": "import_zip", "name": "review-kit",
            "archive": archive({
                "review-kit/SKILL.md": "# Review\nRead rubric.md before review.",
                "review-kit/rubric.md": "Check evidence and cite sources.",
                "review-kit/templates/summary.md": "## Summary",
                "unrelated/ignored.txt": "not part of this Skill",
            }),
        })
        self.assertEqual(result["files"], 3)
        item = next(row for row in self.desk.state()["skills"] if row["id"] == result["id"])
        self.assertEqual(item["path"], "review-kit/SKILL.md")
        loaded = project_skills.load_for_agent(self.desk.db, [result["id"]])
        self.assertEqual(loaded[0]["files"]["rubric.md"], "Check evidence and cite sources.")
        self.assertEqual(loaded[0]["files"]["templates/summary.md"], "## Summary")
        self.assertFalse((self.root / "data" / "skills" / "review-kit" / "unrelated").exists())

    def test_mcp_zip_import_keeps_package_and_requires_explicit_command(self):
        encoded = archive({
            "demo-mcp/server.py": "print('stdio server')\n",
            "demo-mcp/README.md": "Install dependencies manually.",
        })
        inspected = self.desk.call("inspect_mcp_zip", {"archive": encoded, "filename": "demo.zip"})
        self.assertEqual(inspected["command"], "python")
        self.assertEqual(inspected["args"], ["server.py"])
        with self.assertRaises(ValueError):
            self.desk.call("import_mcp_zip", {"archive": encoded, "name": "demo"})
        saved = self.desk.call("import_mcp_zip", {
            "archive": encoded, "name": "demo", "command": inspected["command"],
            "args": inspected["args"],
        })
        package = Path(saved["cwd"])
        self.assertTrue(package.is_relative_to(self.root / "data" / "mcp_packages"))
        self.assertEqual((package / "server.py").read_text(encoding="utf8"), "print('stdio server')\n")
        self.assertTrue((package / "README.md").is_file())

    def test_zip_rejects_windows_paths_duplicates_and_non_regular_entries(self):
        for bad in ("../outside.txt", "folder/../../outside.txt", "CON.txt",
                    "folder/NUL", "folder/name:stream.txt", "C:/outside.txt",
                    "\\server\\share\\file.txt"):
            with self.subTest(name=bad):
                encoded = archive({bad: "blocked"})
                with self.assertRaises(ValueError):
                    project_skills.decode_archive(encoded)

        duplicate = io.BytesIO()
        with zipfile.ZipFile(duplicate, "w") as result:
            result.writestr("Skill.md", "one")
            result.writestr("skill.MD", "two")
        with self.assertRaisesRegex(ValueError, "重复"):
            project_skills.decode_archive(base64.b64encode(duplicate.getvalue()).decode("ascii"))

        linked = io.BytesIO()
        with zipfile.ZipFile(linked, "w") as result:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            result.writestr(info, "target")
        with self.assertRaisesRegex(ValueError, "符号链接"):
            project_skills.decode_archive(base64.b64encode(linked.getvalue()).decode("ascii"))

    def test_bundled_examples_are_registered_once_in_global_catalog(self):
        self.desk.close()
        self.desk = Desk(self.root / "data", demo_resources=True)
        state = self.desk.state()
        skill = next(item for item in state["skills"]
                     if item["name"] == "MCP + Skill 可观察效果演示")
        mcp = next(item for item in state["mcp_servers"]
                   if item["name"] == "可观察效果测试 MCP")
        skill_dir = self.root / "data" / "skills" / skill["name"]
        self.assertTrue((skill_dir / "references" / "verification-checklist.md").is_file())
        self.assertTrue(Path(mcp["cwd"]).is_relative_to(self.root / "data" / "mcp_packages"))
        self.assertEqual(project_skills.load_for_agent(self.desk.db, [skill["id"]])[0]["files"][
            "references/verification-checklist.md"].splitlines()[0], "# 演示检查清单")
        self.desk.close()
        self.desk = Desk(self.root / "data", demo_resources=True)
        self.assertEqual(sum(item["name"] == "MCP + Skill 可观察效果演示"
                             for item in self.desk.state()["skills"]), 1)
        self.assertEqual(sum(item["name"] == "可观察效果测试 MCP"
                             for item in self.desk.state()["mcp_servers"]), 1)


if __name__ == "__main__":
    unittest.main()
