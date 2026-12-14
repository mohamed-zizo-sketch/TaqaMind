import { useEffect, useState } from 'react';
import { taqamindApi } from '@/api/client';
import './performance.css';

export type Measurement={position:number;observation:string;kg:string;confirmed:boolean;source:'exercise'|'measured'};
type Row={position:number;observation:string;label:string;planned_at:string;official:number|null;shadow:number|null;actual:string|null;source:Measurement['source']|null;recorded:string|null;eligible:boolean};
export type PerformanceData={version:string;started:string;rows:Row[]};
type Props={org:string;factory:string;model:string;prediction:string;csrf:string;unauthorized:()=>void;ar:boolean};
function score(rows:Row[],key:'official'|'shadow'){
 const errors=rows.map(r=>Number(r[key])-Number(r.actual));
 const mae=errors.reduce((s,v)=>s+Math.abs(v),0)/errors.length;
 const bias=errors.reduce((s,v)=>s+v,0)/errors.length;
 return {mae,bias};
}
function fmt(n:number|null){return n==null?'—':n.toLocaleString('en-US',{maximumFractionDigits:3})}
export function Performance({org,factory,model,prediction,csrf,unauthorized,ar}:Props){
 const t=(a:string,b:string)=>ar?a:b;
 const [data,set]=useState<PerformanceData|null>(null);
 const [busy,wait]=useState(false);
 const [message,say]=useState('');
 const [problem,warn]=useState(false);
 const [pos,choose]=useState(0);
 const [kg,edit]=useState('');
 const [confirmed,confirm]=useState(false);
 const [source,select]=useState<Measurement['source']|''>('');
 const [filter,show]=useState('prospective');
 const reset=()=>{confirm(false);edit('');select('');say('');warn(false)};
 const request=async(body?:Measurement)=>{
   wait(true);say('');warn(false);
   try{
    const result=await taqamindApi.performance(org,factory,model,prediction,csrf,unauthorized,body);
    set(result);window.dispatchEvent(new Event('performance-updated'));reset();
    if(body){
     const saved=result.rows[body.position];if(!saved)throw new Error('Missing receipt');
     show(body.source==='exercise'?'exercise':saved.eligible?'prospective':'past');
     say(t('اتحفظ القياس للدفعة ','Saved for ')+saved.label);
    }else{
     choose(Math.max(0,result.rows.findIndex(r=>r.actual===null)));
     if(!result.rows.some(r=>r.eligible))show(result.rows.some(r=>r.source==='measured')?'past':result.rows.some(r=>r.source==='exercise')?'exercise':'prospective');
    }
   }catch{
    warn(true);say(t('تعذّر تأكيد الحفظ. حدّث البيانات وراجع الدفعة والصلاحيات قبل إعادة المحاولة.','Could not confirm the result. Refresh and check the batch and permissions before retrying.'));
   }finally{wait(false)}
 };
 useEffect(()=>{
   let active=true;
   wait(true);
   taqamindApi.performance(org,factory,model,prediction,csrf,unauthorized).then(result=>{
    if(!active)return;
    set(result);window.dispatchEvent(new Event("performance-updated"));choose(Math.max(0,result.rows.findIndex(i=>i.actual===null)));
    if(!result.rows.some(i=>i.eligible))show(result.rows.some(i=>i.source==='measured')?'past':result.rows.some(i=>i.source==='exercise')?'exercise':'prospective');
   }).catch(()=>{if(active){warn(true);say(ar?'تعذّر فتح المقارنة. التوقع الرسمي محفوظ.':'Comparison unavailable. The official forecast is saved.')}})
   .finally(()=>{if(active)wait(false)});
   return ()=>{active=false};
 },[org,factory,model,prediction,csrf,unauthorized,ar]);
 const rows=data?.rows??[];
 const r=rows[pos];
 const matches=rows.filter(i=>filter==='exercise'?i.source==='exercise':i.source==='measured'&&i.eligible===(filter==='prospective'));
 const paired=matches.filter(i=>i.official!==null&&i.shadow!==null);
 const scored=matches.filter(i=>i.official!==null);
 const future=r&&Date.parse(r.planned_at)>Date.now();
 const valid=/^(0|[1-9][0-9]{0,5})(\.[0-9]{1,3})?$/.test(kg);
 return <section id="batch-performance" className="bk-panel perf" data-testid="performance">
  <div className="bk-line"><h2>{t('أداء التوقعات','Model performance')}</h2>
    <button type="button" data-testid="open-performance" disabled={busy} onClick={()=>void request()}>{busy?t('جارٍ التحميل…','Loading…'):data?t('تحديث القياسات','Refresh measurements'):t('تشغيل المقارنة','Run shadow comparison')}</button></div>
  <p>{t('للعملية المختارة فقط. نموذج تجريبي مدرّب على بيانات محاكاة يعمل بالتوازي، من غير تغيير توقع المصنع أو التكاليف أو القرارات.','Selected forecast only. A research model trained on simulations runs alongside the official forecast. It never changes costs, decisions or the active model.')}</p>
  {message&&<div className={problem?'bk-error':'perf-msg'} role={problem?'alert':'status'}>{message}</div>}
  {data&&r&&<>
   <div className="perf-split">
   <div>
    <label>{t('دفعة الإنتاج','Production batch')}
     <select data-testid="perf-batch" disabled={busy} value={pos} onChange={e=>{choose(Number(e.target.value));reset()}}>
      {rows.map((i,j)=><option key={i.observation} value={j}>{j+1} · {i.label} {i.actual!==null?'✓':''}</option>)}
     </select></label>
    <p>{t('الإنتاج المخطط','Planned production')} · {new Date(r.planned_at).toLocaleString(ar?'ar-EG':'en-GB')}</p>
    <div className="perf-values">{[t('التوقع الرسمي','Official'),t('التجريبي','Shadow')].map((label,j)=><div key={label}>{label}<strong dir="ltr">{fmt(j?r.shadow:r.official)} kg</strong></div>)}</div>
    {r.shadow===null&&<p>{t('تعذّر إصدار توقع تجريبي. راجع حداثة الدفعة وترتيبها ونطاق المدخلات.','Shadow withheld. Check for a historical match, planning order or unsupported inputs.')}</p>}
    {r.actual!==null?<div className="perf-msg" data-testid="saved-kg"><strong dir="ltr">{r.actual} kg</strong> · {r.source==='exercise'?t('تمرين فقط','Exercise only'):t('قياس أدخله المستخدم','User-reported measurement')}<p>{r.recorded&&new Date(r.recorded).toLocaleString()}</p></div>:
    <form onSubmit={e=>{e.preventDefault();if(source&&confirmed&&valid&&!busy&&!(source==='measured'&&future))void request({position:pos,observation:r.observation,source,kg,confirmed})}}>
     <label>{t('مصدر الرقم','Source')}
      <select required data-testid="perf-source" disabled={busy} value={source} onChange={e=>{select(e.target.value as Measurement['source']);confirm(false);edit('')}}>
       <option value="">{t('اختَر المصدر','Select a source')}</option>
       <option disabled={future} value="measured">{t('فاقد مقاس بعد الإنتاج','Measured after production')}</option>
       <option value="exercise">{t('تمرين بأرقام افتراضية','Simulation exercise')}</option>
      </select></label>
     {future&&<p>{t('الدفعة مستقبلية. القياس الفعلي متاح بعد موعد الإنتاج.','Actuals are available after the planned production time.')}</p>}
     <label>{t('وزن الفاقد للدفعة بالكيلو','Batch waste in kg')}
      <input inputMode="decimal" data-testid="perf-kg" disabled={busy||!source} value={kg} required placeholder="0.000" onChange={e=>{edit(e.target.value.replace(/[٠-٩]/g,c=>String(c.charCodeAt(0)-1632)).replace('٫','.'));confirm(false)}}/></label>
     {kg&&!valid&&<p role="alert">{t('اكتب وزن غير سالب حتى 3 منازل عشرية.','Enter a non-negative weight with up to three decimal places.')}</p>}
     <label className="perf-check"><input type="checkbox" data-testid="perf-confirm" disabled={!source||busy||!valid} checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
     {source==='exercise'?t('تمرين فقط. هيحجز خانة الدفعة دي بشكل نهائي.','Exercise only. This permanently uses this batch slot.'):t('راجعت الوزن وتعريف الفاقد بعد الإنتاج. لا يمكن تعديل القياس بعد الحفظ.','I checked the measured weight and waste definition after production. This entry is permanent.')}</label>
     <button type="submit" data-testid="save-kg" disabled={busy||!source||!valid||!confirmed}>{t('حفظ الوزن','Save weight')}</button>
    </form>}
   </div>
   <div>
    <label>{t('نوع المقارنة','Comparison set')}
     <select data-testid="perf-filter" value={filter} onChange={e=>show(e.target.value)}>
      <option value="prospective">{t('توقعات قبل الإنتاج','Forecasts before production')}</option>
      <option value="past">{t('مراجعة بأثر رجعي','Retrospective review')}</option>
      <option value="exercise">{t('تمارين فقط','Exercises only')}</option>
     </select></label>
    <p>{filter==='exercise'?t('أرقام افتراضية لا تقيس دقة المصنع.','Synthetic entries cannot establish factory accuracy.'):filter==='past'?t('تم تجهيز المقارنة بعد موعد الإنتاج أو على سجل تاريخي.','Compared after the planned date or on historical rows.'):t('سجلات جديدة حُفظ توقعها التجريبي قبل موعد الإنتاج. الأوزان مدخلة يدويًا وغير متحققة مستقلًا.','New records with a shadow snapshot before planned production. Weights are self-reported, not independently verified.')}</p>
    <div className="perf-count"><bdi dir="ltr">{matches.length} / {rows.length}</bdi></div>
    <p>{t('دفعات مسجّلة في المجموعة المختارة','Recorded batches in this set')} · {paired.length} {t('للمقارنة المشتركة','paired')}</p>
    {!!scored.length&&<p>{t('متوسط الخطأ المطلق للتوقع الرسمي','Official mean absolute error')} · {fmt(score(scored,'official').mae)} kg ({scored.length})</p>}
    {paired.length?<><table data-testid="perf-score"><thead><tr><th>{t('نفس الدفعات','Paired')}</th><th>{t('متوسط الخطأ المطلق','MAE')}</th><th>{t('الانحياز','Bias')}</th></tr></thead><tbody>
     {(['official','shadow'] as const).map((k,j)=>{const s=score(paired,k);return <tr key={k}><td>{j?t('التجريبي','Shadow'):t('الرسمي','Official')}</td><td><bdi dir="ltr">{fmt(s.mae)}</bdi></td><td><bdi dir="ltr">{fmt(s.bias)}</bdi></td></tr>})}</tbody></table>
     <div className="perf-bars" aria-hidden="true">{(['official','shadow'] as const).map((k,j)=><div key={k}><span>{j?t('التجريبي','Shadow'):t('الرسمي','Official')}</span><div><i style={{width:(100*score(paired,k).mae/Math.max(.000001,score(paired,'official').mae,score(paired,'shadow').mae))+'%'}}/></div></div>)}</div>
     <p>{t('بالكجم لكل دفعة. الخطأ الأقل أفضل. الانحياز الموجب يعني توقع أعلى من القياس.','kg per batch. Lower MAE is better. Positive bias means overestimation.')}</p></>:<p className="perf-msg">{t('في انتظار وزن لدفعة لها التوقعان.','Waiting for a weight with both forecasts.')}</p>}
    <div className="perf-list">{matches.map(i=><button key={i.observation} type="button" disabled={busy} onClick={()=>{choose(i.position);reset()}}><bdi>{i.label}</bdi><strong dir="ltr">{i.actual} kg</strong></button>)}</div>
    <details><summary>{t('سجل المقارنة','Snapshot details')}</summary><p>{data.version} · {new Date(data.started).toLocaleString()}</p><p>{t('توقع ثابت من نموذج المحاكاة. لا توجد إعادة معايرة تلقائية أو اعتماد صناعي.','Static research forecast. No automatic recalibration or industrial qualification.')}</p></details>
   </div></div>
  </>}
 </section>
}
