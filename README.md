# 纸羽 GradeDesk

面向一线教师的 Windows 作业批改与学情分析工具。当前版本主要用小学英语练习验证，欢迎其他学段、学科的老师带着具体题型参与试用。

## 教师下载与使用（Windows 64 位）

**免安装，无需安装 Python。** [直接下载纸羽 Windows 预览版 ZIP（约 148 MB）](https://github.com/edyeen/GradeDesk/releases/download/v2.0.0-alpha.2/GradeDesk-2.0.0-alpha.2-Windows-x64.zip) · [查看版本说明](https://github.com/edyeen/GradeDesk/releases/tag/v2.0.0-alpha.2)

请使用上方下载链接。GitHub 页面上的绿色「Code → Download ZIP」和发布页的「Source code」下载的是开发源码。

### 第一次使用

1. 右键点击下载的 ZIP，选择「全部解压」。打开解压后的 `GradeDesk` 文件夹，双击 **`GradeDesk.exe`**。请把旁边的 `_internal` 文件夹和程序保存在一起。
2. 勾选已有设备，选择常用纸型或填写宽×高（毫米）。以后可从首页「设备与纸张」修改。
3. 在「设置与高级维护」配置模型连接，使用自己的 API Key。联网识别会发送相关图像或文字，可能产生费用。建议先用无个人信息的练习试批。
4. 新建作业。将教师答案卷排在最前，选择整叠扫描或导入 PDF。手机可扫码连续上传，或在电脑上按文件名导入照片。没有扫描仪也可导入文件。
5. 核对参考答案和答题框，开始批改，集中处理疑点。可导出批注 PDF，或校准后在原卷上套印。关联班级后可归档已确认的结果。

### 按需连接设备

- **手机拍照**　勾选「手机」后，在新作业的整叠入口选择「手机扫码上传」。手机与电脑需处于同一可信局域网，临时地址使用 HTTP 明文传输，请勿分享二维码。按顺序上传 JPEG/PNG，单张不超过 20 MB。拍摄时保留纸张四角，导入后核对裁边。
- **扫描仪或打印机**　直连扫描仪需要 NAPS2，直接打印需要 SumatraPDF。首次套印请用一张试纸核对方向和位置。
- **只用电脑**　可直接导入 PDF 或图片，导出带原卷的批改 PDF，无需安装扫描和打印工具。

更多操作见[使用指南](先读这里.md)。

## 参与试用

欢迎在 Issues 提交设备兼容性反馈、匿名错例和学科评分建议。请先读[参与指南](CONTRIBUTING.md)。

后续计划包括已批作业痕迹分析、可选的学科评分规则包和原创题库。

## 开发者专区（从源码运行）

仅从源码运行时需要安装 Python。Windows 下推荐 Python 3.12，安装时保留 Python Launcher 和 Tcl/Tk。下载并解压源码，双击 `Start.bat`，首次启动需联网安装依赖。

在项目根目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

部分回归测试依赖教师本机的私有样卷，缺少样卷时自动跳过。Windows 构建入口为 `Build_EXE.bat`。

项目源码按 [GNU AGPL-3.0-only](LICENSE) 发布。第三方组件遵循各自的授权条款。
