import { useEffect, useState } from 'react';
import { api, pickOpenFile, pickSaveFile } from '../api';

type Props = { size:string; printer:string; setBusy:(busy:boolean)=>void };

export function DeviceCalibration({size,printer,setBusy}:Props) {
  const [status,setStatus]=useState<{length:number;calibrated:boolean}>();
  const [checked,setChecked]=useState(false);
  const [action,setAction]=useState('');
  const [message,setMessage]=useState('');
  const [error,setError]=useState('');
  useEffect(()=>{
    let active=true;
    const timer=setTimeout(()=>api.deviceSheet('status',size,printer)
      .then(res=>{if(active)setStatus(res);})
      .catch(e=>{if(active)setError(e.message);}),200);
    return ()=>{active=false;clearTimeout(timer);};
  },[size,printer]);

  async function run(kind:string) {
    setAction(kind);setBusy(true);setError('');setMessage('');
    try {
      let path:string|null=null;
      if(kind==='export') path=await pickSaveFile('导出校准纸','纸羽校准纸_'+size+'.pdf',['pdf']);
      if(kind==='import') path=await pickOpenFile('导入扫描后的测试纸',['pdf','png','jpg','jpeg']);
      if(!path && (kind==='import'||kind==='export'))return;
      const res=await api.deviceSheet(kind,size,printer,path,checked);
      setStatus(res);
      setChecked(false);
      setMessage(res.shifts ? '已保存，正反面共用。上、下两处的横纵偏差（毫米）为 '+res.shifts.slice(0,4).join('、')+'。请保存设备设置。'
        : kind==='print'?'已提交打印，请测量纸上的两条线。':'已导出。请选相同纸型，按实际大小打印。');
    } catch(e) {setError((e as Error).message);}
    finally {setAction('');setBusy(false);}
  }
  const btn='rounded-lg border bg-white px-3 py-2 text-sm disabled:opacity-40';
  return <section className="space-y-3 rounded-xl border border-teal-200 bg-teal-50 p-4 text-sm">
    <div className="flex justify-between font-semibold">纸张校准 · {size} mm
      <span className={status?.calibrated?'text-teal-700':'text-amber-700'}>
        {status ? status.calibrated?'已校准 · 正反面共用':'首次套印请校准一次':''}</span></div>
    {status && <>
      <p>① 同一张纸完成测距和五点校准。按实际大小 100% 打印，关闭适应页面。</p>
      <div className="flex gap-2">
        <button disabled={!!action||!printer} className={btn} onClick={()=>void run('print')}>直接打印测试纸</button>
        <button disabled={!!action} className={btn} onClick={()=>void run('export')}>导出测试纸 PDF</button>
      </div>
      <p>② 用尺量中央十字的横线和竖线，两端刻度之间都应为 {status.length} 毫米。若不符，请检查纸型与缩放后重印。</p>
      <label className="flex gap-2 font-semibold"><input disabled={!!action} type="checkbox" checked={checked} onChange={e=>setChecked(e.target.checked)}/>已确认两条线的长度正确</label>
      <p>③ 双点朝左上，只扫正面，保留完整纸边。也可导入扫描件，请勿直接导入原始测试 PDF。</p>
      <div className="flex flex-wrap gap-2">
        <button disabled={!checked||!!action} className="rounded-lg bg-teal-700 px-3 py-2 text-white disabled:opacity-40" onClick={()=>void run('scan')}>扫描并校准</button>
        <button disabled={!checked||!!action} className={btn} onClick={()=>void run('import')}>导入扫描件并校准</button>
        {action==='scan' && <button className={btn} onClick={()=>void api.stopScan()}>停止扫描</button>}
      </div>
    </>}
    {action && <p>正在处理，请稍候…</p>}
    {message && <p className="text-teal-900">{message}</p>}
    {error && <p className="text-red-700">{error}</p>}
  </section>;
}
