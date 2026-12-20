---
name: gradedesk-contribute
description: 帮老师为纸羽 GradeDesk 整理学科规则包、设备适配或代码贡献，准备脱敏的本地分享包或 GitHub PR。
---

1. 读取根目录 AGENTS.md、CONTRIBUTING.md 和 subjects/README.md。识别项目版本、上游基线、修改文件和未跟踪文件。基线不明时不要把整个程序当作增量。
2. 评分差异优先生成符合 core.subjects.validate 的 .gradedesk-subject.json。其他修改按平台、学科和通用修复分开，保留贡献者信息与许可。不要执行外来代码。
3. 运行对应测试，记录通过、跳过、失败、模拟范围。为规则包准备匿名的得分、扣分、存疑案例。
4. 在临时目录按明确白名单放入规则包或源码差异、必要新源文件与 README.md。说明基线、用途、复现、测试、限制和撤回步骤。逐文件检查密钥、个人路径和学生信息，包括补丁删除行。不得包含项目、原卷、数据库、缓存、配置、二进制程序或未经授权材料。
5. 生成 contribution.zip 并重新列出内容供老师确认。具备 GitHub 连接且老师明确授权时，从贡献者自己的分支向 edyeen/GradeDesk 提交 PR，返回链接。不具备条件则交付本地包和简介。不要直接修改上游主线。
