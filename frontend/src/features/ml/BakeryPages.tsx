import {useEffect,useState} from 'react';
import {Link} from 'react-router-dom';
import {useLiveApi} from '@/app/providers/LiveApiProvider';
import {taqamindApi} from '@/api/client';
import type {BakeryReport} from '@/api/bakery';
import {useBakerySession} from './useBakerySession';
import {DecisionPanel} from './DecisionPanel';
import {FactoryReport} from './FactoryReport';
import './bakery.css';
import './pages.css';

export function BakeryPages({ar,page,title}:{ar:boolean;page:string;title:string}){
 const {session,activeOrgId,activeFactoryId,handleUnauthorized,activeFactory}=useLiveApi();
 const draft=useBakerySession()!;
 const [data,show]=useState<BakeryReport|null>(null);
 const [failed,fail]=useState(false);
 const [attempt,retry]=useState(0);
 const {model,run}=draft.selection;
 const {restore}=draft;
 const t=(a:string,e:string)=>ar?a:e;
 useEffect(()=>{
  let disposed=false;
  fail(false);show(null);
  if(session&&activeOrgId&&activeFactoryId){
   taqamindApi.bakeryReport(activeOrgId,activeFactoryId,model,run,handleUnauthorized,page==='reports').then(d=>{
    if(disposed)return;
    if(run&&(run!==d.prediction||model!==d.selected))throw Error();
    restore(d);show(d);
   }).catch(()=>{if(!disposed)fail(true)});
  }
  return ()=>{disposed=true};
 },[model,run,session,activeOrgId,activeFactoryId,handleUnauthorized,attempt,restore,page]);
 const chosen=data&&(!run||run===data.prediction)&&(!model||model===data.selected)?data:null;
 const active=chosen?.versions.some(v=>v.id===chosen.selected&&v.active);
 return <div className="bk-lab tm-pages" data-testid={'live-'+page+'-workspace'}>
  <header className="bk-panel no-print"><div className="bk-line">
   <div><p>{activeFactory?.name}</p><h1>{title}</h1></div>
   {chosen?.prediction&&<label>{t('توقع محفوظ','Saved forecast')}
    <select value={chosen.prediction} disabled={draft.status==='pending'} data-testid="source-run"  onChange={e=>draft.choose(chosen.selected!,e.target.value)}>
    {chosen.runs.map((r,i)=><option key={r.id} value={r.id}>#{chosen.runs.length-i} · {new Date(r.issued).toLocaleString(ar?'ar-EG':'en-GB')} · {r.count} {t('دفعات','batches')}</option>)}
    </select></label>}
  </div>
  {chosen?.can_plan&&draft.status&&<p role="status" data-testid={'report-'+draft.status}>
   {draft.status==='pending'?t('جاري حفظ الملاحظة…','Saving note…'):draft.status==='failed'?t('لم تُحفظ الملاحظة. انسخها وحدّث الصفحة.','Note not saved. Copy it and refresh.'):draft.status==='edited'?t('تعديلات غير محفوظة. أعد الحساب لحفظها.','Unsaved changes. Recalculate to save.'):t('محفوظ للمصنع','Saved for this factory')+' · '+draft.stamp?.revision+' · '+new Date(draft.stamp!.saved_at).toLocaleString(ar?'ar-EG':'en-GB')}
  </p>}
  </header>
  {!session||!activeFactoryId?<p>{t('سجّل الدخول واختار المصنع.','Sign in and choose a factory.')}</p>:failed?
    <div role="alert">{t('تعذر تحميل التوقع المختار.','Selected forecast unavailable.')} <button onClick={()=>{draft.choose('','');retry(x=>x+1)}}>{t('تحميل أحدث توقع','Load latest forecast')}</button></div>:
    !chosen?<p role="status">{t('بنراجع بيانات المصنع…','Checking factory data…')}</p>:
    !chosen.prediction?<section className="bk-panel">{t('مفيش توقع منشور للنموذج ده.','This model has no published forecast.')}<Link to="/workspace/ml">{t('اختيار نموذج وتشغيل التنبؤ','Choose a model and run a forecast')}</Link></section>:
    page==='reports'?<FactoryReport key={chosen.prediction} data={chosen} ar={ar}/>:
    !active?<div>{t('المقارنة تحتاج توقع من النموذج النشط.','Select a forecast from the active model.')} <button onClick={()=>draft.choose('','')}>{t('تحميل النموذج النشط','Load active model')}</button></div>:
    <DecisionPanel key={chosen.prediction} data={chosen} ar={ar} page={page}/>}
 </div>
}
