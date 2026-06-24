---
name: ftp-checker
description: FTP 作业提交检查流程指南。当用户询问作业提交情况时使用此技能。
always: true
---

# FTP 作业检查流程

当用户询问作业提交相关问题时，按以下流程操作。

## 首次使用：保存配置

当用户首次提供 FTP 信息（如"帮我查 FTP 上 172.16.3.242 的云服务2班作业"）时：

1. 用 `manage_ftp_profiles` 检查是否已有匹配的课程配置
2. 如果没有，询问用户是否保存为课程配置
3. 保存时需要收集：
   - 服务器：host、port、encoding
   - 账号：username、password（建议用 password_env）
   - 课程：subject、base_path、aliases、student_keywords
4. 用 `manage_ftp_profiles` 的 `add_server` → `add_account` → `add_course` 依次保存

## 查询流程

用户说"查XX作业"或"XX交齐了吗"时：

1. 用 `manage_ftp_profiles(action="resolve", name="XX")` 匹配课程
2. 如果没匹配到，提示用户先添加配置
3. 匹配到后，**复述确认**：
   ```
   即将扫描：
   - 科目：{subject}
   - FTP 路径：{base_path}
   - 使用账号：{username}
   - 查询关键词：{student_keyword}
   确认开始扫描吗？
   ```
4. 用户确认后，调用 `scan_ftp_submissions(course="...", submitter_keyword="...")`

## 判断"交齐了吗"

当用户问是否交齐时：

1. 用 `manage_ftp_profiles(action="show", name="...")` 查看 `expected_assignments`
2. 如果有 expected_assignments：
   - 对比扫描结果中的已提交目录和预期列表
   - 列出缺失的作业
   - 报告"已提交 X/Y 项，缺：第N周、第M周..."
3. 如果没有 expected_assignments：
   - 只列出已提交的文件
   - 明确提示"未设置预期作业清单，无法准确判断是否交齐"
   - 建议用户补充 expected_assignments

## 密码安全

- 不要在对话中明文输出密码
- 日志和工具返回值中密码自动显示为 `***`
- 建议用户使用 `password_env` 从环境变量读取密码

## 扫描结果解读

- `matched_by: file_name` — 文件名直接包含关键词
- `matched_by: directory_name` — 文件在学生个人子目录中
- `status: submitted` — 已提交，文件大小正常
- `status: empty_file` — 文件大小为 0，可能需要重新提交
- `status: empty_dir` — 学生目录存在但无文件
- `status: not_found` — 未找到匹配
- `status: error` — 目录无法读取
