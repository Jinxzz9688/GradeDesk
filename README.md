# 纸羽 · GradeDesk 3.0（本地定制版）

面向日常教学作业批改与原卷精准套印的桌面智能阅卷工作台（纯 Python FastAPI 核心引擎 + Apple HIG 风格 React Web 独立桌面窗口）。

老师准备好空白卷或手写答案卷，导入整班学生的扫描件或照片后，系统自动对齐版面、逐题识别手写作答并集中展示疑点；复核确认后既可导出带红笔批注的电子作业与成绩单，也可导出**仅含批注的 1:1 套印 PDF** 直接把红勾与红圈印回学生原纸。

---

## 核心特性与本地定制增强

1. **五步标准批改闭环**
   - **① 导入试题与参考答案** → **② 核对答案与题框** → **③ 选模式批改、配花名册** → **④ 疑点集中快刷** → **⑤ 原卷套印与班级讲评**。
2. **内置小学语文专项批改规则包（默认启用）**
   - 预置 `小学语文 v1.0` 规则包（位于 `subjects/primary_chinese.gradedesk-subject.json`），支持在第 1 步自由切换其他学科或导入自定义 `.gradedesk-subject.json`：
     - **忠实转录不自动脑补**：手写识别严格保留错别字、漏笔多笔、偏旁误写与实际标调；划改处只取最终保留答案。
     - **字词与默写严判**：看拼音写词语、同音字辨析、古诗文默写等要求无错别字且符合题干，生造词或缺漏笔画判错。
     - **开放与多答案题按题干给分**：形近字组词、仿写改写句子、阅读理解问答不死扣参考答案字面措辞，符合题干要求且无错别字即得分。
3. **多厂商模型中心与四工序分级路由**
   - 内置 **Google Gemini（原生接口 & OpenAI 兼容接口，含 Gemini 3.5 / 3.8 Flash、Flash-Lite、Gemini 4 Neon）**、**阿里百炼（通义千问 Qwen）**、**火山方舟（豆包 Seed 2.0）**、**硅基流动（SiliconFlow）**、**DeepSeek 官方**、**智谱 GLM**、**月之暗面 Kimi**、**OpenRouter** 及 **本机离线 Ollama / LM Studio**。
   - 支持智能分级路由、跨厂商异构双盲复核、单模型直通与四槽位自定义编排。API Key 通过本机系统级加密（Windows DPAPI / macOS Keychain）安全存储。
4. **Apple HIG 桌面视觉体验与全链路脱敏诊断**
   - 遵循 Apple Human Interface Guidelines 双层材质规范（通透侧边栏与悬浮顶栏 + 高对比度分组内容卡片、分段控件与无障碍焦点环）。
   - 内置本机轮转日志与一键脱敏诊断报告导出（自动擦除密钥、令牌与本机隐私路径）。

---

## 快速启动与开发构建（Windows）

### 1. 日常启动
双击根目录 **`Start.bat`**，自动检测虚拟环境、构建前端资源并以独立桌面应用窗口（Edge / Chrome `--app` 模式）打开工作台。

### 2. 命令行运行测试
```powershell
# Python 离线单元测试
.\.venv\Scripts\python.exe -m unittest discover -s tests

# Web 前端单元测试与生产构建
cd desktop
npm test
npm run build
```

### 3. 打包独立桌面版
运行 `Build_Desktop_Win.bat`（Windows）或 `bash Build_Desktop_Mac.sh`（macOS Apple Silicon）。

---

## 许可协议

本项目基于开源项目 GradeDesk 3.0 架构独立定制维护，遵循 [GNU AGPL-3.0-only](LICENSE) 协议，数据安全说明详见 [SECURITY.md](SECURITY.md)。
