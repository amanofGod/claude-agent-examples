"""Tests for resume workflow tools — scan, read, OCR, extract, build, generate."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from agent.tools.resume_tools import (
    ScanMaterialsTool,
    ReadDocumentTool,
    ReadImageTextTool,
    ExtractResumeFactsTool,
    BuildProfileDbTool,
    GenerateResumeTool,
    _read_pdf,
    _read_docx,
    _read_text_file,
)


# ── scan_materials ────────────────────────────────────────────────


class TestScanMaterials:
    def test_scan_directory(self, tmp_path):
        (tmp_path / "resume.pdf").write_bytes(b"fake")
        (tmp_path / "photo.jpg").write_bytes(b"fake")
        (tmp_path / "notes.txt").write_text("hello")
        (tmp_path / "ignore.py").write_text("print()")

        tool = ScanMaterialsTool()
        result = json.loads(tool.execute(root_path=str(tmp_path)))

        assert result["total_files"] == 3
        exts = {f["ext"] for f in result["files"]}
        assert ".pdf" in exts
        assert ".jpg" in exts
        assert ".txt" in exts
        assert ".py" not in exts

    def test_scan_nonexistent(self):
        tool = ScanMaterialsTool()
        result = json.loads(tool.execute(root_path="/nonexistent"))
        assert "error" in result

    def test_scan_not_dir(self, tmp_path):
        f = tmp_path / "file.txt"
        f.write_text("hi")
        tool = ScanMaterialsTool()
        result = json.loads(tool.execute(root_path=str(f)))
        assert "error" in result

    def test_scan_recursive_false(self, tmp_path):
        (tmp_path / "a.pdf").write_bytes(b"fake")
        sub = tmp_path / "sub"
        sub.mkdir()
        (sub / "b.pdf").write_bytes(b"fake")

        tool = ScanMaterialsTool()
        result = json.loads(tool.execute(root_path=str(tmp_path), recursive=False))
        assert result["total_files"] == 1

    def test_file_types_detected(self, tmp_path):
        (tmp_path / "doc.pdf").write_bytes(b"fake")
        (tmp_path / "img.png").write_bytes(b"fake")
        (tmp_path / "text.md").write_text("# hi")

        tool = ScanMaterialsTool()
        result = json.loads(tool.execute(root_path=str(tmp_path)))
        types = {f["name"]: f["type"] for f in result["files"]}
        assert types["doc.pdf"] == "document"
        assert types["img.png"] == "image"
        assert types["text.md"] == "document"


# ── read_document ─────────────────────────────────────────────────


class TestReadDocument:
    def test_read_txt(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("Hello World\nSecond line")
        tool = ReadDocumentTool()
        result = json.loads(tool.execute(file_path=str(f)))
        assert result["document_type"] == "text"
        assert "Hello World" in result["extracted_text"]

    def test_read_markdown(self, tmp_path):
        f = tmp_path / "test.md"
        f.write_text("# Title\n\nContent here")
        tool = ReadDocumentTool()
        result = json.loads(tool.execute(file_path=str(f)))
        assert result["document_type"] == "markdown"
        assert "Title" in result["extracted_text"]

    def test_read_docx_paragraphs(self, tmp_path):
        try:
            from docx import Document
        except ImportError:
            pytest.skip("python-docx not installed")

        doc = Document()
        doc.add_paragraph("First paragraph")
        doc.add_paragraph("Second paragraph")
        f = tmp_path / "test.docx"
        doc.save(str(f))

        tool = ReadDocumentTool()
        result = json.loads(tool.execute(file_path=str(f)))
        assert result["document_type"] == "docx"
        assert "First paragraph" in result["extracted_text"]
        assert len(result["paragraphs"]) == 2

    def test_read_docx_tables(self, tmp_path):
        try:
            from docx import Document
        except ImportError:
            pytest.skip("python-docx not installed")

        doc = Document()
        doc.add_paragraph("Above table")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Name"
        table.cell(0, 1).text = "Score"
        table.cell(1, 0).text = "Alice"
        table.cell(1, 1).text = "95"
        f = tmp_path / "test.docx"
        doc.save(str(f))

        tool = ReadDocumentTool()
        result = json.loads(tool.execute(file_path=str(f)))
        assert len(result["tables"]) == 1
        assert "Alice" in result["extracted_text"]

    def test_read_nonexistent(self):
        tool = ReadDocumentTool()
        result = json.loads(tool.execute(file_path="/nonexistent"))
        assert "error" in result

    def test_read_unsupported_format(self, tmp_path):
        f = tmp_path / "test.xyz"
        f.write_text("data")
        tool = ReadDocumentTool()
        result = json.loads(tool.execute(file_path=str(f)))
        assert "error" in result


# ── read_image_text ───────────────────────────────────────────────


class TestReadImageText:
    def test_ocr_not_installed(self, tmp_path):
        """When RapidOCR is not installed, should return warning, not crash."""
        f = tmp_path / "test.png"
        f.write_bytes(b"fake png")

        tool = ReadImageTextTool()
        result = json.loads(tool.execute(image_path=str(f)))
        # Should either work or return a warning about RapidOCR
        if result.get("warnings"):
            assert "RapidOCR" in result["warnings"][0] or "OCR" in result["warnings"][0]
        # Must not crash
        assert isinstance(result, dict)

    def test_nonexistent_file(self):
        tool = ReadImageTextTool()
        result = json.loads(tool.execute(image_path="/nonexistent.png"))
        assert "error" in result

    def test_unsupported_format(self, tmp_path):
        f = tmp_path / "test.bmp"
        f.write_bytes(b"fake")
        tool = ReadImageTextTool()
        result = json.loads(tool.execute(image_path=str(f)))
        assert "error" in result


# ── extract_resume_facts ──────────────────────────────────────────


class TestExtractResumeFacts:
    def test_extract_awards(self):
        text = "2024年获得全国大学生程序设计竞赛一等奖"
        tool = ExtractResumeFactsTool()
        result = json.loads(tool.execute(text=text, source_file="award.pdf"))
        awards = [f for f in result["facts"] if f["type"] == "award"]
        assert len(awards) >= 1
        assert any("竞赛" in f["title"] or "奖" in f["title"] for f in awards)

    def test_extract_projects(self):
        text = "项目名称：基于云服务的企业管理系统\n负责开发了后端API服务"
        tool = ExtractResumeFactsTool()
        result = json.loads(tool.execute(text=text, source_file="project.pdf"))
        projects = [f for f in result["facts"] if f["type"] == "project"]
        assert len(projects) >= 1

    def test_extract_certificates(self):
        text = "证书：CET-6 550分，计算机等级考试二级"
        tool = ExtractResumeFactsTool()
        result = json.loads(tool.execute(text=text, source_file="cert.pdf"))
        certs = [f for f in result["facts"] if f["type"] == "certificate"]
        assert len(certs) >= 1

    def test_extract_education(self):
        text = "教育经历：XX大学 计算机科学与技术 本科"
        tool = ExtractResumeFactsTool()
        result = json.loads(tool.execute(text=text, source_file="edu.pdf"))
        edu = [f for f in result["facts"] if f["type"] == "education"]
        assert len(edu) >= 1

    def test_all_facts_have_source(self):
        text = "获得一等奖，参与了XX系统开发，证书CET-6"
        tool = ExtractResumeFactsTool()
        result = json.loads(tool.execute(text=text, source_file="test.pdf"))
        for f in result["facts"]:
            assert f["source_file"] == "test.pdf"
            assert f["evidence"]

    def test_empty_text(self):
        tool = ExtractResumeFactsTool()
        result = json.loads(tool.execute(text="", source_file="empty.pdf"))
        assert "error" in result

    def test_dedup(self):
        text = "获得一等奖\n获得一等奖"
        tool = ExtractResumeFactsTool()
        result = json.loads(tool.execute(text=text, source_file="test.pdf"))
        titles = [f["title"] for f in result["facts"]]
        # Should not have exact duplicates
        assert len(titles) == len(set(titles))


# ── build_profile_db ─────────────────────────────────────────────


class TestBuildProfileDb:
    def test_merge_and_save(self, tmp_path):
        facts1 = {
            "source_file": "a.pdf",
            "facts": [
                {"type": "award", "title": "一等奖", "description": "竞赛", "date": "",
                 "keywords": [], "source_file": "a.pdf", "evidence": "获奖", "confidence": "medium"},
            ]
        }
        facts2 = {
            "source_file": "b.pdf",
            "facts": [
                {"type": "project", "title": "XX系统", "description": "开发", "date": "",
                 "keywords": [], "source_file": "b.pdf", "evidence": "项目", "confidence": "medium"},
            ]
        }

        out_path = tmp_path / "profile.json"
        tool = BuildProfileDbTool()
        result = json.loads(tool.execute(
            facts_json=json.dumps([facts1, facts2]),
            output_path=str(out_path),
        ))

        assert result["total_facts"] == 2
        assert out_path.exists()
        saved = json.loads(out_path.read_text(encoding="utf-8"))
        assert len(saved) == 2

    def test_dedup(self, tmp_path):
        facts = [
            {"type": "award", "title": "一等奖", "description": "", "date": "",
             "keywords": [], "source_file": "a.pdf", "evidence": "x", "confidence": "medium"},
            {"type": "award", "title": "一等奖", "description": "", "date": "",
             "keywords": [], "source_file": "b.pdf", "evidence": "y", "confidence": "medium"},
        ]
        out_path = tmp_path / "profile.json"
        tool = BuildProfileDbTool()
        result = json.loads(tool.execute(
            facts_json=json.dumps(facts),
            output_path=str(out_path),
        ))
        assert result["total_facts"] == 1


# ── generate_resume ──────────────────────────────────────────────


class TestGenerateResume:
    @pytest.fixture
    def profile_file(self, tmp_path):
        facts = [
            {"type": "education", "title": "XX大学 计算机 本科", "description": "", "date": "",
             "keywords": ["计算机"], "source_file": "edu.pdf", "evidence": "教育经历", "confidence": "high"},
            {"type": "project", "title": "云服务管理系统", "description": "基于云的企业管理系统", "date": "",
             "keywords": ["云服务", "Python"], "source_file": "proj.pdf", "evidence": "项目", "confidence": "high"},
            {"type": "award", "title": "程序设计竞赛一等奖", "description": "", "date": "",
             "keywords": ["竞赛"], "source_file": "award.pdf", "evidence": "获奖", "confidence": "medium"},
        ]
        f = tmp_path / "profile_facts.json"
        f.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")
        return str(f)

    def test_generate_internship(self, profile_file, tmp_path):
        tool = GenerateResumeTool()
        result = json.loads(tool.execute(
            profile_path=profile_file,
            style="internship",
            output_path=str(tmp_path / "out"),
        ))
        assert result["status"] == "ok"
        assert Path(result["resume_files"][0]).exists()
        content = Path(result["resume_files"][0]).read_text(encoding="utf-8")
        assert "云服务管理系统" in content

    def test_generate_project_based(self, profile_file, tmp_path):
        tool = GenerateResumeTool()
        result = json.loads(tool.execute(
            profile_path=profile_file,
            style="project_based",
            output_path=str(tmp_path / "out"),
        ))
        assert result["status"] == "ok"
        content = Path(result["resume_files"][0]).read_text(encoding="utf-8")
        assert "核心项目" in content

    def test_generate_concise(self, profile_file, tmp_path):
        tool = GenerateResumeTool()
        result = json.loads(tool.execute(
            profile_path=profile_file,
            style="concise",
            output_path=str(tmp_path / "out"),
        ))
        assert result["status"] == "ok"

    def test_generate_self_intro(self, profile_file, tmp_path):
        tool = GenerateResumeTool()
        result = json.loads(tool.execute(
            profile_path=profile_file,
            style="self_introduction",
            output_path=str(tmp_path / "out"),
        ))
        assert result["status"] == "ok"
        content = Path(result["resume_files"][0]).read_text(encoding="utf-8")
        assert "面试" in content

    def test_missing_info_detected(self, tmp_path):
        """Profile with no education should flag missing info."""
        facts = [
            {"type": "project", "title": "XX", "description": "", "date": "",
             "keywords": [], "source_file": "a.pdf", "evidence": "x", "confidence": "medium"},
        ]
        f = tmp_path / "profile.json"
        f.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")

        tool = GenerateResumeTool()
        result = json.loads(tool.execute(
            profile_path=str(f),
            style="internship",
            output_path=str(tmp_path / "out"),
        ))
        assert "教育经历" in str(result["missing_info"])

    def test_no_evidence_excluded(self, tmp_path):
        """Facts without evidence should not be used in resume."""
        facts = [
            {"type": "project", "title": "有证据项目", "description": "", "date": "",
             "keywords": [], "source_file": "a.pdf", "evidence": "real", "confidence": "high"},
            {"type": "project", "title": "无证据项目", "description": "", "date": "",
             "keywords": [], "source_file": "", "evidence": "", "confidence": "low"},
        ]
        f = tmp_path / "profile.json"
        f.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")

        tool = GenerateResumeTool()
        result = json.loads(tool.execute(
            profile_path=str(f),
            style="internship",
            output_path=str(tmp_path / "out"),
        ))
        content = Path(result["resume_files"][0]).read_text(encoding="utf-8")
        assert "有证据项目" in content
        assert "无证据项目" not in content


# ── Subagent prompts ─────────────────────────────────────────────


class TestSubagentPrompts:
    def test_yuedanghui_prompt(self):
        from pathlib import Path
        prompt = Path("templates/subagents/yuedanghui.md").read_text(encoding="utf-8")
        assert "阅档辉" in prompt
        assert "PDF" in prompt
        assert "OCR" in prompt
        assert "不负责写简历" in prompt or "只负责" in prompt

    def test_danganming_prompt(self):
        from pathlib import Path
        prompt = Path("templates/subagents/danganming.md").read_text(encoding="utf-8")
        assert "档案明" in prompt
        assert "extract_resume_facts" in prompt or "抽取" in prompt
        assert "证据" in prompt or "source_file" in prompt

    def test_resumejie_prompt(self):
        from pathlib import Path
        prompt = Path("templates/subagents/resumejie.md").read_text(encoding="utf-8")
        assert "履历杰" in prompt
        assert "profile_facts.json" in prompt
        assert "不能凭空编造" in prompt or "不凭空" in prompt

    def test_subagents_registered(self):
        from pathlib import Path
        from agent.subagents.registry import SubagentRegistry
        from agent.skills import SkillsLoader

        templates_dir = Path("templates")
        skills = SkillsLoader(templates_dir / "skills")
        reg = SubagentRegistry(templates_dir / "subagents", skills)

        assert reg.get("yuedanghui") is not None
        assert reg.get("danganming") is not None
        assert reg.get("resumejie") is not None
        assert reg.get("阅档辉") is not None
        assert reg.get("档案明") is not None
        assert reg.get("履历杰") is not None
