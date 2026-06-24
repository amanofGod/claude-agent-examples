---
name: ftp-checker
description: FTP 作业提交检查流程指南。当用户询问作业提交情况时使用此技能。
always: true
---

# FTP 作业检查流程

当用户询问作业提交相关问题时，按以下流程操作。

## 信息抽取

从用户输入中提取以下信息（AssignmentQuery 字段）：

| 字段 | 来源示例 |
|------|----------|
| intent | "交齐了吗"→check_complete, "交了没"→check_submitted, "列出提交"→list_submissions |
| subject | "云服务企业解决方案2班" |
| username | "upload_2728" |
| password | "upload_2728"（和用户名一样） |
| host | "172.16.3.242" |
| base_path | "/云服务企业解决方案2班" |
| student_keywords | ["郭润炜", "2340231121"] |
| expected_assignments | ["第1周", "第2周", ...] |

## 查询判断规则

| 意图 | 必需字段 | 可选字段 |
|------|----------|----------|
| check_submitted | base_path + student_keywords | expected_assignments |
| list_submissions | base_path + student_keywords | - |
| check_complete | base_path + student_keywords + expected_assignments | - |

- 如果用户问"交齐了吗"但没有 expected_assignments：降级为 list_submissions，提示无法准确判断
- 如果用户提供了课程名/别名，先用 manage_ftp_profiles resolve 匹配已有配置

## 首次使用：保存配置

当用户首次提供 FTP 信息时：

1. 用 `manage_ftp_profiles(action="resolve", name="XX")` 检查是否已有匹配
2. 如果没有，询问用户是否保存为课程配置
3. 保存顺序：`add_server` → `add_account` → `add_course`
4. 密码建议用 password_env 方式存储

## 查询流程

1. 抽取信息后，复述确认（密码脱敏）：
   ```
   即将扫描：
   - 科目：{subject}
   - FTP 路径：{base_path}
   - 账号：{username}
   - 关键词：{student_keywords}
   - 预期作业：{expected_assignments 或 "未设置"}
   确认开始扫描吗？
   ```

2. 用户确认后调用 `scan_ftp_submissions`

3. 如果有 expected_assignments，工具会自动输出交齐检查结果

## 扫描后保存

查询完成后，如果用户提供了新的 subject/base_path/account/expected_assignments：
- 询问"是否要保存为课程配置，方便下次直接查询？"
- 用户同意后调用 manage_ftp_profiles 保存

## 密码安全

- 不要在对话中明文输出密码
- 工具返回值中密码自动显示为 `***`
- 建议用户使用 `password_env` 从环境变量读取

## 结果状态说明

- `matched_by: file_name` — 文件名直接包含关键词
- `matched_by: directory_name` — 文件在学生个人子目录中
- `status: submitted` — 已提交，文件大小正常
- `status: empty_file` — 文件大小为 0
- `status: empty_dir` — 学生目录存在但无文件
- `status: not_found` — 未找到匹配
- `status: error` — 目录无法读取
