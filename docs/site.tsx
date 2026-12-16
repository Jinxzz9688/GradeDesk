"use client";
import {useState,useRef} from "react";
import {Monitor,Smartphone,ScanLine,Printer,PrinterCheck,Download,Check,ChevronRight,BookOpen,MessageSquareText,Layers,ChartNoAxesCombined,FileCheck2,ExternalLink,Menu,X} from "lucide-react";
const repo="https://github.com/edyeen/GradeDesk";
const zip=repo+"/releases/download/v2.0.0-beta.1/GradeDesk-2.0.0-beta.1-Windows-x64.zip";
const devices=["Windows 电脑","手机","独立扫描仪","彩色打印机","打印扫描一体机"];
const icons=[Monitor,Smartphone,ScanLine,Printer,PrinterCheck];
const features=[
 ["整叠导入","教师答案卷放在最前面，接着放学生卷。也可以把照片或 PDF 导入电脑。"],
 ["识别与批改","核对参考答案和答题框后，AI 按题批改。看不清的字、划改和有分歧的题会集中列出。"],
 ["老师核对","用「疑点快刷」查看局部放大图，按 1 判对、2 判错、3 标未作答、4 判半对。可展开整卷查看。"],
 ["留下批注与学情","导出批注，或校准打印机后将红勾印在原卷上。绑定名单后，把核对结果归入个人学情档案。"]
];
const plans=[
 ["已有设备","软件安装与适配","先免费试用。遇到设备连接、扫描顺序或套印偏移问题，可以提交型号和现象，登记适配需求。"],
 ["整班扫卷","扫描仪 + 软件","用自己的电脑，搭配汉王 HW-3125 双面扫描仪。想在纸上留红勾，可另配奔图 ST313W，双面作业需手动翻面打印。"],
 ["希望少占桌面","打印扫描一体机 + 软件","可参考带自动输稿器的爱普生 L5298。双面作业分两次扫描。购买前确认驱动、输稿和纸张尺寸是否适合自己的作业。"]
];
export default function Home(){
 const [d,set]=useState([true,false,false,false,false,false]);
 const [menu,toggle]=useState(false);
 const [category,select]=useState("使用问题"),[message,edit]=useState(""),[status,notify]=useState(""),[pending,wait]=useState(false);
 const key=useRef("");
 const [pc,phone,scan,print,aio,color]=d, scanner=scan||aio, red=print||(aio&&color);
 function change(i:number){const next=d.map((v,n)=>i===n?!v:v);if(!next[4])next[5]=false;set(next)}
 function feedback(type:string){select(type);notify("");location.hash="feedback";document.getElementById("message")?.focus({preventScroll:true})}

 return <>
 <header><div className="wrap bar"><a className="brand" href="#home"><span/>纸羽 <b>GradeDesk</b></a>
 <nav className={menu?"open":""} onClick={()=>toggle(false)}><a href="#product">产品功能</a><a href="#setup">搭建教程</a><a href="#plans">设备方案</a><a href="#feedback">问题反馈</a></nav>
 <a className="git" href={repo} target="_blank" rel="noreferrer"><svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor"><path d="M12 .8a11.4 11.4 0 0 0-3.6 22.2c.6.1.8-.2.8-.5v-2c-3.3.7-4-1.4-4-1.4-.5-1.4-1.3-1.7-1.3-1.7-1.1-.8.1-.8.1-.8 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.7 1.3 3.4 1 .1-.7.4-1.2.7-1.5-2.6-.3-5.4-1.3-5.4-5.7 0-1.3.5-2.4 1.3-3.2-.2-.3-.6-1.6.1-3.2 0 0 1-.3 3.4 1.2a12 12 0 0 1 6.2 0C17.9 5 19 5.3 19 5.3c.6 1.6.2 2.9.1 3.2.8.8 1.2 1.9 1.2 3.2 0 4.4-2.7 5.4-5.4 5.7.5.4.9 1.1.9 2.1v3c0 .3.2.6.8.5A11.4 11.4 0 0 0 12 .8"/></svg>GitHub<ExternalLink size={15}/></a>
 <button className="mobile" aria-label="展开导航" aria-expanded={menu} onClick={()=>toggle(!menu)}>{menu?<X/>:<Menu/>}</button></div></header>
 <main id="home"><div className="wash"><section className="wrap hero">
 <div><div className="eyebrow"><i/> 免费开源 · Windows 桌面版</div>
 <h1>AI 批改作业，<br/><em>红勾印回原卷。</em></h1>
 <p>把整班纸质作业交给纸羽，集中核对有疑问的题目。<br className="large"/>从批改到讲评，学生依然能拿到自己的那张练习纸。</p>
 <div className="actions"><a className="btn" href={zip}><Download size={20}/>下载 Windows 版</a><a className="btn light" href="#setup"><BookOpen size={19}/>查看搭建教程</a></div>
 <small>64 位预览版 · 解压即用 · 无需安装 Python　<a href={repo+"/releases"}>全部版本</a></small></div>
 <div className="art" role="img" aria-label="纸羽识别英语练习上的手写单词和选择题，并在原卷上标出红勾与错题圈"/></section></div>
<section className="wrap"><h2>从核对到出纸</h2><p>英语练习实拍 · 早期版本演示。先用一张复印件试印，再放回学生原卷。</p><div className="plans">{["review","print","output"].map((x,i)=><div key={x}><img src={"./"+x+".jpg"} style={{width:"100%",aspectRatio:"2.4",objectFit:"cover"}} alt=""/>{["屏幕核对","原卷批注特写","彩色打印机出纸"][i]}</div>)}</div></section>
 <section id="setup" className="wrap setup">
 <h2>你手边有哪些设备？</h2><p>勾选已有设备，可多选。下方会显示适合你的搭建步骤。</p>
 <div className="equipment">{devices.map((name,i)=>{const Icon=icons[i];return <button key={name} aria-pressed={d[i]} onClick={()=>change(i)}><Icon size={30} strokeWidth={1.6}/>{name}<span>{d[i]&&<Check size={14} strokeWidth={3}/>}</span></button>})}</div>
 {aio&&<label><input type="checkbox" checked={color} onChange={()=>change(5)}/> 一体机支持彩色打印</label>}
 <div className="guide"><div><strong>{!pc?"先准备一台 Windows 电脑":scanner?"扫描导入":phone?"手机拍照导入":"PDF 或图片导入"}{pc&&(red?" · 原卷彩印":" · 导出 PDF")}</strong><a href="#plans">查看设备建议<ChevronRight size={16}/></a></div>
 {!pc&&<p className="notice">纸羽目前在 Windows 64 位电脑上运行。手机可拍照传卷，无法独立完成批改。可以先借用学校的电脑，再按下面的步骤试用。</p>}
 <ol>
 <li><b>解压并启动</b>　<a href={zip}>下载压缩包</a>，全部解压到本机后打开 GradeDesk.exe。在「设备与纸张」勾选设备，选择实际纸型，例如 A4 或 16K。</li>
 <li><b>连接 AI</b>　在「设置与高级维护」中打开批改连接，选择百炼官方，填写自己的 <a href="https://help.aliyun.com/zh/model-studio/get-api-key" target="_blank" rel="noreferrer">千问 API Key</a>，测试连接并保存。模型按使用量计费。联网会发送相关图文，请先用匿名样卷。</li>
 <li><b>导入两三份试卷试批</b>　{scanner?<>安装厂商驱动和 <a href="https://www.naps2.com/download" target="_blank" rel="noreferrer">NAPS2</a>，选中扫描设备。教师答案卷排第一，学生卷依次放好。用 300 dpi 彩色扫描，双面保留空白页。{phone&&"也可以用手机扫码上传照片。"}</>:phone?"手机与电脑接入同一局域网，按电脑提示扫码，先拍教师答案卷，再拍学生卷。纸面铺平、四角拍全。也可以传到电脑再按文件名导入。":"先用现有 PDF 或按页码排好序的图片。新建作业，导入教师答案卷或空白试卷，再导入学生卷。没有文件时，可先用学校的复印机扫描成 PDF。"}</li>
 <li><b>确认后再批整班</b>　检查参考答案、题号和答题框。先试批一份，确认无串题再继续。到「核对疑点」逐题确认。</li>
 <li><b>{red?"把批注印回原卷":"在电脑上看结果"}</b>　{red?<>直接打印需 <a href="https://www.sumatrapdfreader.org/download-free-pdf-viewer" target="_blank" rel="noreferrer">SumatraPDF</a>。先用一张复印件按实际大小校准，再按批次顺序放回原卷，只打印批注。单面打印机请分正反两次进纸。</>:"在「打印与讲评」导出 PDF，或在屏幕上讲评。没有彩印设备也能核对、统计和归档。"}</li>
 </ol></div>
 <details><summary>电脑能扫描或打印，纸羽却连不上怎么办？</summary><p>先用厂商软件试扫或打印测试页，再检查驱动、NAPS2 的 TWAIN / WIA 来源和系统打印队列。仍无法直连时，先从厂商软件导出图片或 PDF，再用纸羽导入。批注 PDF 也可用系统打印。适配时可以把设备型号、系统版本和脱敏报错提供给 AI 或开发者，必要时向厂商索取 SDK。请勿上传密钥、学生卷或名单。</p></details></section>
 <div className="tint"><section id="product" className="wrap"><h2>从收作业到讲评</h2><div className="grid">{features.map(([title,desc],i)=>{const Icon=[Layers,ScanLine,FileCheck2,ChartNoAxesCombined][i];return <article key={title}><Icon/><h3>{title}</h3><p>{desc}</p></article>})}</div><p>AI 仍可能读错手写字母、涂改或跨行作答。新题型请先小批试用，抽查已判结果。</p></section></div>
 <section className="wrap" id="plans"><h2>按需要添置设备</h2><p>软件可以免费下载。安装服务与设备套装正在征集需求，暂未开售，登记意向无需付款。</p>
 <div className="plans">{plans.map(([tag,title,desc],i)=><article key={tag}><strong>{tag}</strong><h3>{title}</h3><p>{desc}</p><button onClick={()=>feedback(i?"套装意向":"设备适配")}>{i?"登记套装意向":"反馈适配需求"}<ChevronRight size={17}/></button></article>)}</div></section>
<div className="tint"><section className="wrap feedback" id="feedback"><div><h2>遇到问题，或想找人搭建？</h2><p>公开反馈请说明纸型、型号和操作步骤，别上传姓名、原卷或密钥。提交时需要 GitHub 账号。</p><a className="btn" href={repo+"/issues/new/choose"}>在 GitHub 提交反馈</a></div><div><strong>微信咨询 · 安装、设备适配与学校定制</strong><p>扫码时请备注「纸羽」和设备型号。服务范围和费用提前商定。</p><img width="180" src="./contact.png" alt="微信咨询二维码"/></div></section></div>
 </main><footer className="wrap">纸羽 GradeDesk　·　AGPL-3.0　<a href={repo}>查看源代码</a></footer></>
}
import {createRoot} from "react-dom/client";createRoot(document.getElementById("root")!).render(<Home/>);