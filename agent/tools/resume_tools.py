"""Resume workflow tools — material scanning, document parsing, OCR, fact extraction."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from .base import Tool, tool_parameters
from .schema import StringSchema, BooleanSchema, ArraySchema, tool_parameters_schema

logger = logging.getLogger(__name__)

# ── Supported file types ──────────────────────────────────────────

_MATERIAL_EXTENSIONS = {
    ".pdf", ".docx", ".doc", ".txt", ".md",
    ".png", ".jpg", ".jpeg",
}

_DOC_EXTENSIONS = {".pdf", ".docx", ".doc", ".txt", ".md"}
_IMG_EXTENSIONS = {".png", ".jpg", ".jpeg"}


# ── Tool 1: scan_materials ───────────────────────────────────────


@tool_parameters(tool_parameters_schema(
    root_path=StringSchema("材料文件夹路径"),
    recursive=BooleanSchema("是否递归扫描子目录（默认 true）", nullable=True),
))
class ScanMaterialsTool(Tool):
    name = "scan_materials"
    description = (
        "扫描本地文件夹，找出所有支持的材料文件（PDF、Word、图片、TXT、Markdown）。"
        "返回文件路径、类型、大小、是否可读取。"
    )
    read_only = True

    def execute(self, root_path: str, recursive: bool | None = None, **kwargs) -> str:
        root = Path(root_path)
        if not root.exists():
            return json.dumps({"error": f"路径不存在: {root_path}"}, ensure_ascii=False)
        if not root.is_dir():
            return json.dumps({"error": f"不是目录: {root_path}"}, ensure_ascii=False)

        do_recursive = recursive if recursive is not None else True
        files = []
        pattern = "**/*" if do_recursive else "*"

        for p in sorted(root.glob(pattern)):
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext not in _MATERIAL_EXTENSIONS:
                continue

            file_type = "unknown"
            if ext in _DOC_EXTENSIONS:
                file_type = "document"
            elif ext in _IMG_EXTENSIONS:
                file_type = "image"

            readable = True
            warnings = []
            if ext == ".doc":
                readable = False
                warnings.append(".doc 格式暂不支持，请转为 .docx")
            if ext in (".png", ".jpg", ".jpeg"):
                try:
                    from rapidocr_onnxruntime import RapidOCR
                except ImportError:
                    warnings.append("RapidOCR 未安装，图片文字识别不可用")

            files.append({
                "path": str(p),
                "name": p.name,
                "ext": ext,
                "type": file_type,
                "size": p.stat().st_size,
                "readable": readable,
                "warnings": warnings,
            })

        return json.dumps({
            "root": str(root),
            "total_files": len(files),
            "files": files,
        }, ensure_ascii=False, indent=2)


# ── Tool 2: read_document ────────────────────────────────────────


def _read_pdf(path: str) -> dict:
    """Extract text from PDF using PyMuPDF."""
    try:
        import fitz
    except ImportError:
        return {"error": "PyMuPDF 未安装，无法读取 PDF"}

    try:
        doc = fitz.open(path)
    except Exception as e:
        return {"error": f"无法打开 PDF: {e}"}

    pages = []
    total_text = ""
    for i, page in enumerate(doc):
        text = page.get_text()
        total_text += text
        pages.append({"page": i + 1, "text": text.strip()})
    doc.close()

    warnings = []
    if len(total_text.strip()) < 100:
        warnings.append("PDF 文本内容极少，可能是扫描件，建议使用 OCR")

    return {
        "document_type": "pdf",
        "pages": len(pages),
        "extracted_text": total_text.strip(),
        "page_texts": pages,
        "warnings": warnings,
    }


def _read_docx(path: str) -> dict:
    """Extract text and tables from DOCX using python-docx."""
    try:
        from docx import Document
    except ImportError:
        return {"error": "python-docx 未安装，无法读取 Word 文档"}

    try:
        doc = Document(path)
    except Exception as e:
        return {"error": f"无法打开 DOCX: {e}"}

    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]

    tables = []
    for table in doc.tables:
        rows = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            rows.append(cells)
        tables.append(rows)

    full_text = "\n\n".join(paragraphs)
    for i, table in enumerate(tables):
        table_text = "\n".join(" | ".join(row) for row in table)
        full_text += f"\n\n[表格 {i + 1}]\n{table_text}"

    return {
        "document_type": "docx",
        "extracted_text": full_text.strip(),
        "paragraphs": paragraphs,
        "tables": tables,
        "warnings": [],
    }


def _read_text_file(path: str) -> dict:
    """Read TXT or Markdown file."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            text = Path(path).read_text(encoding="gbk")
        except Exception as e:
            return {"error": f"无法读取文件: {e}"}
    except Exception as e:
        return {"error": f"无法读取文件: {e}"}

    ext = Path(path).suffix.lower()
    return {
        "document_type": "markdown" if ext == ".md" else "text",
        "extracted_text": text.strip(),
        "warnings": [],
    }


@tool_parameters(tool_parameters_schema(
    file_path=StringSchema("文件路径（支持 PDF、DOCX、TXT、MD）"),
))
class ReadDocumentTool(Tool):
    name = "read_document"
    description = (
        "读取文档内容。支持 PDF、DOCX、TXT、Markdown。"
        "PDF 用 PyMuPDF 提取文本，DOCX 提取段落和表格，TXT/MD 直接读取。"
        "输出统一 markdown 格式。"
    )
    read_only = True

    def execute(self, file_path: str, **kwargs) -> str:
        p = Path(file_path)
        if not p.exists():
            return json.dumps({"error": f"文件不存在: {file_path}"}, ensure_ascii=False)

        ext = p.suffix.lower()
        if ext == ".pdf":
            result = _read_pdf(str(p))
        elif ext in (".docx",):
            result = _read_docx(str(p))
        elif ext in (".txt", ".md"):
            result = _read_text_file(str(p))
        elif ext == ".doc":
            return json.dumps({"error": ".doc 格式暂不支持，请转为 .docx"}, ensure_ascii=False)
        else:
            return json.dumps({"error": f"不支持的文件格式: {ext}"}, ensure_ascii=False)

        result["source_file"] = str(p)
        return json.dumps(result, ensure_ascii=False, indent=2)


# ── Tool 3: read_image_text ──────────────────────────────────────


@tool_parameters(tool_parameters_schema(
    image_path=StringSchema("图片文件路径（支持 PNG、JPG、JPEG）"),
))
class ReadImageTextTool(Tool):
    name = "read_image_text"
    description = (
        "使用 OCR 读取图片中的文字。使用 RapidOCR（本地轻量模型，不需要 API key）。"
        "OCR 不可用时返回 warning，不会崩溃。"
    )
    read_only = True

    def execute(self, image_path: str, **kwargs) -> str:
        p = Path(image_path)
        if not p.exists():
            return json.dumps({"error": f"文件不存在: {image_path}"}, ensure_ascii=False)

        ext = p.suffix.lower()
        if ext not in _IMG_EXTENSIONS:
            return json.dumps({"error": f"不支持的图片格式: {ext}"}, ensure_ascii=False)

        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            return json.dumps({
                "source_file": str(p),
                "ocr_text": "",
                "confidence": None,
                "warnings": ["RapidOCR 未安装，图片文字识别不可用。请运行: pip install rapidocr-onnxruntime"],
            }, ensure_ascii=False, indent=2)

        try:
            ocr = RapidOCR()
            result, elapse = ocr(str(p))
        except Exception as e:
            return json.dumps({
                "source_file": str(p),
                "ocr_text": "",
                "confidence": None,
                "warnings": [f"OCR 执行失败: {e}"],
            }, ensure_ascii=False, indent=2)

        if not result:
            return json.dumps({
                "source_file": str(p),
                "ocr_text": "",
                "confidence": None,
                "warnings": ["OCR 未识别到文字"],
            }, ensure_ascii=False, indent=2)

        # result is list of [bbox, text, confidence]
        texts = []
        confidences = []
        for item in result:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                texts.append(str(item[1]))
                if len(item) >= 3:
                    confidences.append(float(item[2]))

        avg_conf = sum(confidences) / len(confidences) if confidences else None

        return json.dumps({
            "source_file": str(p),
            "ocr_text": "\n".join(texts),
            "confidence": round(avg_conf, 3) if avg_conf else None,
            "warnings": [],
        }, ensure_ascii=False, indent=2)


# ── Tool 4: extract_resume_facts ─────────────────────────────────


@tool_parameters(tool_parameters_schema(
    text=StringSchema("材料文本内容"),
    source_file=StringSchema("来源文件路径"),
))
class ExtractResumeFactsTool(Tool):
    name = "extract_resume_facts"
    description = (
        "从材料文本中抽取简历相关事实。抽取类型：获奖、项目、证书、技能、教育、实习/社团经历。"
        "每条事实必须包含 source_file 和 evidence。"
    )
    read_only = True

    def execute(self, text: str, source_file: str = "", **kwargs) -> str:
        if not text.strip():
            return json.dumps({"error": "文本内容为空"}, ensure_ascii=False)

        facts = []

        # Pattern-based extraction
        facts.extend(self._extract_awards(text, source_file))
        facts.extend(self._extract_projects(text, source_file))
        facts.extend(self._extract_certificates(text, source_file))
        facts.extend(self._extract_skills(text, source_file))
        facts.extend(self._extract_education(text, source_file))
        facts.extend(self._extract_experiences(text, source_file))

        # Deduplicate by title similarity
        facts = self._dedup_facts(facts)

        return json.dumps({
            "source_file": source_file,
            "total_facts": len(facts),
            "facts": facts,
        }, ensure_ascii=False, indent=2)

    def _extract_awards(self, text: str, source: str) -> list[dict]:
        facts = []
        patterns = [
            r"(?:获得|荣获|获奖|奖项|奖励|奖项名称)[：:]\s*(.+)",
            r"(.+(?:奖|竞赛|比赛).{0,20}(?:一|二|三|特|金|银|铜|优秀|一等|二等|三等).{0,10}奖)",
            r"(?:奖项|award|prize)[：:]\s*(.+)",
        ]
        for pat in patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                title = m.group(1).strip()[:100]
                if len(title) > 5:
                    facts.append({
                        "type": "award",
                        "title": title,
                        "description": title,
                        "date": "",
                        "keywords": self._extract_keywords(title),
                        "source_file": source,
                        "evidence": m.group(0).strip()[:200],
                        "confidence": "medium",
                    })
        return facts

    def _extract_projects(self, text: str, source: str) -> list[dict]:
        facts = []
        patterns = [
            r"(?:项目名称|项目|project)[：:]\s*(.+)",
            r"(?:负责|参与|主导|开发了?|实现了?|搭建了?)\s*(.{5,80}(?:系统|平台|工具|应用|网站|服务|框架|项目))",
        ]
        for pat in patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                title = m.group(1).strip()[:100]
                if len(title) > 5:
                    facts.append({
                        "type": "project",
                        "title": title,
                        "description": title,
                        "date": "",
                        "keywords": self._extract_keywords(title),
                        "source_file": source,
                        "evidence": m.group(0).strip()[:200],
                        "confidence": "medium",
                    })
        return facts

    def _extract_certificates(self, text: str, source: str) -> list[dict]:
        facts = []
        patterns = [
            r"(?:证书|资质|认证|certificate|certification)[：:]\s*(.+)",
            r"((?:CET|TOEFL|IELTS|GRE|计算机等级|普通话|驾照|AWS|Azure|GCP|PMP|CKA)[^。\n]{0,50})",
        ]
        for pat in patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                title = m.group(1).strip()[:100]
                if len(title) > 3:
                    facts.append({
                        "type": "certificate",
                        "title": title,
                        "description": title,
                        "date": "",
                        "keywords": self._extract_keywords(title),
                        "source_file": source,
                        "evidence": m.group(0).strip()[:200],
                        "confidence": "medium",
                    })
        return facts

    def _extract_skills(self, text: str, source: str) -> list[dict]:
        facts = []
        patterns = [
            r"(?:技能|技术栈|熟悉|掌握|精通|skills?)[：:]\s*(.+)",
            r"(?:Python|Java|C\+\+|JavaScript|TypeScript|Go|Rust|SQL|React|Vue|Docker|Kubernetes|Linux|Git|AWS|Azure)[^。\n]{0,30}",
        ]
        for pat in patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                title = m.group(1).strip()[:100] if m.lastindex else m.group(0).strip()[:100]
                if len(title) > 2:
                    facts.append({
                        "type": "skill",
                        "title": title,
                        "description": title,
                        "date": "",
                        "keywords": self._extract_keywords(title),
                        "source_file": source,
                        "evidence": m.group(0).strip()[:200],
                        "confidence": "low",
                    })
        return facts

    def _extract_education(self, text: str, source: str) -> list[dict]:
        facts = []
        patterns = [
            r"(?:学校|大学|学院|学历|教育经历|education)[：:]\s*(.+)",
            r"(.+(?:大学|学院|学校|University|College|Institute).{0,30}(?:本科|硕士|博士|学士|研究生|Bachelor|Master|PhD)?)",
        ]
        for pat in patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                title = m.group(1).strip()[:100]
                if len(title) > 5:
                    facts.append({
                        "type": "education",
                        "title": title,
                        "description": title,
                        "date": "",
                        "keywords": self._extract_keywords(title),
                        "source_file": source,
                        "evidence": m.group(0).strip()[:200],
                        "confidence": "medium",
                    })
        return facts

    def _extract_experiences(self, text: str, source: str) -> list[dict]:
        facts = []
        patterns = [
            r"(?:实习|工作|社团|学生会|志愿者|经历|experience)[：:]\s*(.+)",
            r"((?:在|于).{2,20}(?:实习|任职|担任|工作).{0,50})",
        ]
        for pat in patterns:
            for m in re.finditer(pat, text, re.IGNORECASE):
                title = m.group(1).strip()[:100]
                if len(title) > 5:
                    facts.append({
                        "type": "experience",
                        "title": title,
                        "description": title,
                        "date": "",
                        "keywords": self._extract_keywords(title),
                        "source_file": source,
                        "evidence": m.group(0).strip()[:200],
                        "confidence": "medium",
                    })
        return facts

    def _extract_keywords(self, text: str) -> list[str]:
        """Extract simple keywords from text."""
        # Split by common delimiters and filter
        words = re.split(r"[，,、；;：:（）()\s]+", text)
        return [w.strip() for w in words if len(w.strip()) > 1][:10]

    def _dedup_facts(self, facts: list[dict]) -> list[dict]:
        """Remove near-duplicate facts by title similarity."""
        seen = set()
        result = []
        for f in facts:
            key = f["title"].lower().strip()[:30]
            if key not in seen:
                seen.add(key)
                result.append(f)
        return result


# ── Tool 5: build_profile_db ─────────────────────────────────────


@tool_parameters(tool_parameters_schema(
    facts_json=StringSchema("facts JSON 字符串（来自 extract_resume_facts 的输出）"),
    output_path=StringSchema("输出路径（默认 data/profile/profile_facts.json）", nullable=True),
))
class BuildProfileDbTool(Tool):
    name = "build_profile_db"
    description = (
        "合并多个文件抽取出的简历事实，去重，标注 confidence，保存为 profile_facts.json。"
    )

    def execute(self, facts_json: str, output_path: str | None = None, **kwargs) -> str:
        try:
            input_data = json.loads(facts_json)
        except (json.JSONDecodeError, TypeError):
            return json.dumps({"error": "facts_json 不是有效的 JSON"}, ensure_ascii=False)

        # Accept both single result and array of results
        all_facts = []
        if isinstance(input_data, list):
            for item in input_data:
                if isinstance(item, dict) and "facts" in item:
                    all_facts.extend(item["facts"])
                elif isinstance(item, dict) and "type" in item:
                    all_facts.append(item)
        elif isinstance(input_data, dict):
            if "facts" in input_data:
                all_facts = input_data["facts"]
            elif "type" in input_data:
                all_facts = [input_data]

        # Deduplicate
        deduped = self._dedup(all_facts)

        # Sort by type
        type_order = {"award": 0, "project": 1, "certificate": 2, "skill": 3, "education": 4, "experience": 5}
        deduped.sort(key=lambda f: (type_order.get(f.get("type", ""), 9), f.get("title", "")))

        out = output_path or "data/profile/profile_facts.json"
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(deduped, ensure_ascii=False, indent=2), encoding="utf-8")

        # Count by type
        by_type: dict[str, int] = {}
        for f in deduped:
            t = f.get("type", "unknown")
            by_type[t] = by_type.get(t, 0) + 1

        return json.dumps({
            "total_facts": len(deduped),
            "by_type": by_type,
            "output_path": str(out_path),
        }, ensure_ascii=False, indent=2)

    def _dedup(self, facts: list[dict]) -> list[dict]:
        seen = set()
        result = []
        for f in facts:
            title = f.get("title", "").strip()
            ftype = f.get("type", "")
            key = f"{ftype}:{title.lower()[:50]}"
            if key not in seen and title:
                seen.add(key)
                result.append(f)
        return result


# ── Tool 6: generate_resume ──────────────────────────────────────


@tool_parameters(tool_parameters_schema(
    profile_path=StringSchema("profile_facts.json 路径"),
    target_role=StringSchema("目标岗位（可选，用于针对性调整）", nullable=True),
    style=StringSchema(
        "简历风格",
        enum=["internship", "project_based", "concise", "self_introduction"],
    ),
    output_path=StringSchema("输出路径（默认 data/resumes/）", nullable=True),
))
class GenerateResumeTool(Tool):
    name = "generate_resume"
    description = (
        "根据 profile_facts.json 生成简历。支持四种风格："
        "internship（实习简历）、project_based（项目导向）、concise（简约版）、self_introduction（面试自我介绍提纲）。"
        "每条内容必须基于有证据的 facts，不凭空编造。"
    )

    def execute(
        self,
        profile_path: str,
        target_role: str | None = None,
        style: str = "internship",
        output_path: str | None = None,
        **kwargs,
    ) -> str:
        p = Path(profile_path)
        if not p.exists():
            return json.dumps({"error": f"profile 文件不存在: {profile_path}"}, ensure_ascii=False)

        try:
            facts = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            return json.dumps({"error": f"读取 profile 失败: {e}"}, ensure_ascii=False)

        if not isinstance(facts, list):
            return json.dumps({"error": "profile_facts.json 格式错误，应为数组"}, ensure_ascii=False)

        # Filter facts with evidence
        verified = [f for f in facts if f.get("evidence") and f.get("source_file")]
        unverified = [f for f in facts if not f.get("evidence") or not f.get("source_file")]

        # Generate based on style
        if style == "internship":
            md = self._gen_internship(verified, target_role)
        elif style == "project_based":
            md = self._gen_project(verified, target_role)
        elif style == "concise":
            md = self._gen_concise(verified, target_role)
        elif style == "self_introduction":
            md = self._gen_self_intro(verified, target_role)
        else:
            return json.dumps({"error": f"不支持的风格: {style}"}, ensure_ascii=False)

        # Missing info report
        missing = []
        has_awards = any(f["type"] == "award" for f in verified)
        has_projects = any(f["type"] == "project" for f in verified)
        has_edu = any(f["type"] == "education" for f in verified)
        if not has_edu:
            missing.append("教育经历（学校、专业、学历）")
        if not has_projects:
            missing.append("项目经历（课程项目、个人项目、开源贡献）")
        if not has_awards:
            missing.append("获奖经历（竞赛、奖学金、荣誉）")

        # Save
        out_dir = Path(output_path) if output_path else Path("data/resumes")
        out_dir.mkdir(parents=True, exist_ok=True)
        resume_path = out_dir / f"resume_{style}.md"
        resume_path.write_text(md, encoding="utf-8")

        summary_path = out_dir / "resume_summary.md"
        summary = self._gen_summary(verified, unverified, style, target_role)
        summary_path.write_text(summary, encoding="utf-8")

        if missing:
            missing_path = out_dir / "missing_info.md"
            missing_path.write_text(
                "# 缺失信息\n\n以下内容在材料中未找到，建议补充：\n\n" +
                "\n".join(f"- {m}" for m in missing),
                encoding="utf-8",
            )

        from .agent_result import AgentResult, make_agent_markdown

        # Build user-visible summary
        sections = []
        sections.append((
            f"简历版本：{style}",
            f"生成文件：\n- {resume_path}\n- {summary_path}",
        ))
        sections.append((
            "使用材料：",
            f"- 已验证事实：{len(verified)} 条\n- 未验证（无证据）：{len(unverified)} 条",
        ))

        warnings = []
        if missing:
            warnings.append(f"缺失信息：{', '.join(missing)}")

        md = make_agent_markdown(
            agent_name="履历杰",
            task=f"生成{style}简历",
            summary=f"已生成 {style} 风格简历，使用 {len(verified)} 条有证据的事实",
            sections=sections,
            warnings=warnings if warnings else None,
            next_actions=["补齐缺失信息后可生成正式版"],
        )

        result = AgentResult(
            agent="resumejie",
            agent_display_name="履历杰",
            task=f"生成{style}简历",
            status="ok",
            summary=f"已生成 {style} 风格简历",
            resume_files=[str(resume_path), str(summary_path)],
            used_facts=[f for f in verified[:10]],
            missing_info=missing,
            artifacts=[str(resume_path), str(summary_path)],
            user_visible_markdown=md,
        )
        return result.to_json()

    def _gen_internship(self, facts: list[dict], role: str | None) -> str:
        role_line = f"目标岗位：{role}" if role else ""
        sections = [
            "# 简历",
            "",
        ]
        if role_line:
            sections.extend([role_line, ""])

        # Education
        edu = [f for f in facts if f["type"] == "education"]
        if edu:
            sections.append("## 教育经历")
            for f in edu:
                sections.append(f"- {f['title']}")
                if f.get("date"):
                    sections.append(f"  - 时间：{f['date']}")
            sections.append("")

        # Projects
        projects = [f for f in facts if f["type"] == "project"]
        if projects:
            sections.append("## 项目经历")
            for f in projects:
                sections.append(f"### {f['title']}")
                sections.append(f"- {f.get('description', '')}")
                if f.get("keywords"):
                    sections.append(f"- 技术关键词：{', '.join(f['keywords'])}")
                sections.append(f"- 来源：{f.get('source_file', '未知')}")
                sections.append("")

        # Awards
        awards = [f for f in facts if f["type"] == "award"]
        if awards:
            sections.append("## 获奖经历")
            for f in awards:
                sections.append(f"- {f['title']}")
            sections.append("")

        # Skills
        skills = [f for f in facts if f["type"] == "skill"]
        if skills:
            sections.append("## 技能")
            for f in skills:
                sections.append(f"- {f['title']}")
            sections.append("")

        # Certificates
        certs = [f for f in facts if f["type"] == "certificate"]
        if certs:
            sections.append("## 证书")
            for f in certs:
                sections.append(f"- {f['title']}")
            sections.append("")

        return "\n".join(sections)

    def _gen_project(self, facts: list[dict], role: str | None) -> str:
        projects = [f for f in facts if f["type"] == "project"]
        other = [f for f in facts if f["type"] != "project"]

        sections = ["# 项目导向简历", ""]
        if role:
            sections.extend([f"目标岗位：{role}", ""])

        if projects:
            sections.append("## 核心项目")
            for i, f in enumerate(projects, 1):
                sections.append(f"### 项目 {i}: {f['title']}")
                sections.append(f"- {f.get('description', '')}")
                if f.get("keywords"):
                    sections.append(f"- 技术栈：{', '.join(f['keywords'])}")
                sections.append(f"- 证据来源：{f.get('source_file', '未知')}")
                sections.append("")

        if other:
            sections.append("## 其他经历")
            for f in other:
                sections.append(f"- [{f['type']}] {f['title']}")
            sections.append("")

        return "\n".join(sections)

    def _gen_concise(self, facts: list[dict], role: str | None) -> str:
        sections = ["# 简约简历", ""]
        if role:
            sections.append(f"目标：{role}")
            sections.append("")

        by_type: dict[str, list] = {}
        for f in facts:
            by_type.setdefault(f["type"], []).append(f)

        for t in ["education", "project", "award", "skill", "certificate", "experience"]:
            items = by_type.get(t, [])
            if items:
                label = {"education": "教育", "project": "项目", "award": "获奖",
                         "skill": "技能", "certificate": "证书", "experience": "经历"}.get(t, t)
                sections.append(f"**{label}**：" + " | ".join(f["title"] for f in items))
                sections.append("")

        return "\n".join(sections)

    def _gen_self_intro(self, facts: list[dict], role: str | None) -> str:
        sections = ["# 面试自我介绍提纲", ""]
        if role:
            sections.append(f"应聘岗位：{role}")
            sections.append("")

        sections.append("## 开场（30秒）")
        sections.append("- 姓名、学校、专业")
        sections.append("- 应聘岗位")
        sections.append("")

        projects = [f for f in facts if f["type"] == "project"]
        if projects:
            sections.append("## 项目经历（1-2分钟）")
            for f in projects[:3]:
                sections.append(f"### {f['title']}")
                sections.append(f"- 背景：为什么做这个项目")
                sections.append(f"- 职责：你负责了什么")
                sections.append(f"- 成果：做出了什么结果")
                sections.append(f"- 证据：{f.get('source_file', '')}")
                sections.append("")

        awards = [f for f in facts if f["type"] == "award"]
        if awards:
            sections.append("## 亮点（30秒）")
            for f in awards[:3]:
                sections.append(f"- {f['title']}")
            sections.append("")

        sections.append("## 收尾（15秒）")
        sections.append("- 为什么想加入贵公司")
        sections.append("- 你的优势是什么")

        return "\n".join(sections)

    def _gen_summary(self, verified: list, unverified: list, style: str, role: str | None) -> str:
        lines = [
            "# 简历生成摘要",
            "",
            f"风格：{style}",
            f"目标岗位：{role or '未指定'}",
            f"已验证事实：{len(verified)} 条",
            f"未验证事实：{len(unverified)} 条",
            "",
            "## 已使用的事实",
        ]
        for f in verified:
            lines.append(f"- [{f['type']}] {f['title']} ← {f.get('source_file', '?')}")

        if unverified:
            lines.extend(["", "## 未使用（缺少证据）"])
            for f in unverified:
                lines.append(f"- [{f['type']}] {f['title']}")

        return "\n".join(lines)
