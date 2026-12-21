"""Local troubleshooting guide. Never collect project data or device identifiers."""

GUIDE = """没有扫描仪或打印机也能批改
在 Windows 电脑上打开「开始新作业」，导入 PDF 或照片。照片按文件名排序，仅手写答案模式需要教师卷排在最前。第 5 步可导出带原卷的批改 PDF。手机扫码需要手机和电脑在同一可信局域网，连接不通可把照片复制到电脑。

扫描仪连不上
1. 先用厂商软件试扫一张。失败时核对 USB 或网络连接，到品牌官网下载对应型号、Windows 版本的正式驱动。
2. 厂商软件能扫时，先导出整叠 PDF 或图片，保留空白背面。平板扫描仪也可逐页保存后导入。
3. 要直接控制输稿器，关闭占用设备的软件，在 NAPS2 中分别试用 TWAIN 或 WIA。回到「设备与纸张」重新检测并选中该设备，也可在「扫描设备与 NAPS2」填写可用的配置名。双面进纸需设备支持。

打印机连不上
先确认打印队列中没有未完成的任务，避免重复打印。用 Windows 打印测试页，失败时从厂商官网下载驱动。测试页正常时，在「打印连接」选择 SumatraPDF.exe 并填写完整打印机名称。也可直接导出仅批注 PDF，用阅读器按实际大小 100% 在一张复印件上试印。带原卷的 PDF 用于电子查看或白纸重印，不要套印到原卷上。

仍然无法直连
可以复制下面的提问给 AI，或者请厂商提供 Windows SDK（软件开发工具包）、命令行文档、示例代码和授权范围。标准驱动能用时通常无需定制。不要上传学生作业、姓名、密钥、账号、完整日志或未获授权的厂商文件。"""

AI_REQUEST = """我在 Windows [版本] 使用纸羽 GradeDesk [版本]。设备为 [品牌和完整型号]，通过 [USB/网络] 连接。纸型 [尺寸]，希望 [单面/双面扫描或按原尺寸套印]。厂商软件或系统测试页 [结果]，NAPS2 或 SumatraPDF [结果]，纸羽 [操作和脱敏后的错误提示]。
请先查厂商官方驱动与兼容性说明，给我不用改代码的排查步骤和导入/导出替代办法。若确需修改，请基于 https://github.com/edyeen/GradeDesk 的独立副本，只改设备连接部分，保留现有设备、文件导入和模板坐标。先提供修改计划、匿名单页试验、缺页和重复打印防护、回退方法。不要让我安装来历不明的驱动或提供账号密钥。"""


def show(parent, error=''):
    import tkinter as tk
    from tkinter import ttk
    win=tk.Toplevel(parent)
    win.title('设备连接帮助')
    win.transient(parent)
    win.geometry(f'{min(740,win.winfo_screenwidth()-48)}x{min(600,win.winfo_screenheight()-110)}')
    bar=ttk.Frame(win,padding=10)
    bar.pack(side='bottom',fill='x')
    def copy():
        win.clipboard_clear()
        win.clipboard_append(AI_REQUEST)
        button.configure(text='已复制空白模板，请自行填入型号')
    button=ttk.Button(bar,text='复制给 AI 的提问模板',command=copy)
    button.pack(side='left')
    ttk.Button(bar,text='关闭',command=win.destroy).pack(side='right')
    body=tk.Text(win,wrap='word',padx=14,pady=12,spacing3=5,relief='flat',font='TkDefaultFont')
    scroll=ttk.Scrollbar(win,command=body.yview)
    scroll.pack(side='right',fill='y')
    body.configure(yscrollcommand=scroll.set)
    body.pack(fill='both',expand=True)
    body.insert('end',('本次操作未完成\n'+str(error)[:500]+'\n\n' if error else '')+GUIDE+'\n\n给 AI 的提问模板\n'+AI_REQUEST)
    body.configure(state='disabled')
    win.bind('<Escape>',lambda _:win.destroy())
    win.focus_set()
