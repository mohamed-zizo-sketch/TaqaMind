import {useState} from 'react';
import {Printer} from 'lucide-react';
import {Link} from 'react-router-dom';
import {TaqaMindLogo} from '@/components/ui/TaqaMindLogo';
import {useLiveApi} from '@/app/providers/LiveApiProvider';
import type {BakeryReport} from '@/api/bakery';
import {useBakerySession} from './useBakerySession';

export function FactoryReport({data:d,ar}:{data:BakeryReport;ar:boolean}){
 const t=(a:string,b:string)=>ar?a:b;
 const {activeFactory,organizations,activeOrgId}=useLiveApi();
 const draft=useBakerySession()!;
 const [revision,select]=useState(0);
 const past=d.can_plan?d.history.find(s=>s.revision===revision):undefined;
 const cost=past?past.cost:draft.cost;
 const answer=past?past.decision:draft.answer;
 const note=past?past.note:draft.note;
 const values=past?(past.options??{...past.rates,action:'',capacity:'',expense:'',alternative:'',residual:''}):draft.values;
 const stamp=past??(draft.status==='saved'?draft.stamp:null);
 const run=d.runs.find(r=>r.id===d.prediction);
 const model=d.versions.find(v=>v.id===d.selected);
 const costView=d.can_plan&&cost?.prediction===d.prediction?cost:null;
 const plan=costView&&answer?.prediction===d.prediction?answer:null;
 const kg=t('كجم','kg'),egp=t('جنيه','EGP');
 const fmt=(x:number)=>x.toLocaleString('en-US',{maximumFractionDigits:6});
 const issued=d.rows.filter(r=>r.status==='issued'&&r.estimate!=null);
 const mass=issued.reduce((n,r)=>n+r.estimate!,0);
 const output=d.rows.every(r=>r.planned&&r.planned>0)?d.rows.reduce((n,r)=>n+r.planned!,0):null;
 const ranked=issued.filter(r=>r.planned&&r.planned>0).sort((a,b)=>b.estimate!/b.planned!-a.estimate!/a.planned!);
 const biggest=issued.slice().sort((a,b)=>b.estimate!-a.estimate!)[0];
 const top=ranked[0];
 const rate=(v:number,q:number)=>(100*v/q).toFixed(3)+'%';
 const action=values.action==='weigh'?t('مراجعة الوزن والجرعات','Weighing and dosing'):values.action==='handling'?t('النقل والتعبئة','Transfer and packing'):t('بدء التشغيل وتغيير المنتج','Start-up and changeovers');
 return <>
  <div className="bk-line no-print"><span>{t('التقرير مرتبط بتوقع المصنع. اطبع نسخة أو احفظها PDF.','Linked to this factory forecast. Print or save as PDF.')}</span>
  {d.can_plan&&d.history.length>0&&<label>{t('نسخة التقرير','Report version')} <select data-testid="history-version" value={revision} onChange={e=>select(Number(e.target.value))}>
   <option value={0}>{t('الحالية','Current')}</option>
   {d.history.map(v=><option key={v.revision} value={v.revision}>#{v.revision} · {new Date(v.saved_at).toLocaleString(ar?'ar-EG':'en-GB')} · {v.decision?t('خطة','Plan'):t('تكلفة','Cost')}</option>)}
  </select></label>}
  <button className="flow-link"  data-testid="print-report" onClick={()=>window.print()}><Printer size={18}/>{t('طباعة أو حفظ PDF','Print or save PDF')}</button></div>
  <article className="tm-sheet" data-testid="factory-report" lang={ar?'ar':'en'} dir={ar?'rtl':'ltr'}>
   <header><TaqaMindLogo/><span>{organizations.find(o=>o.organization_id===activeOrgId)?.name} · {activeFactory?.name}</span></header>
   {stamp&&costView&&<p data-testid="version-label">{t('نسخة محفوظة','Saved version')} #{stamp.revision} · {new Date(stamp.saved_at).toLocaleString(ar?'ar-EG':'en-GB')} {past&&t('· نسخة سابقة للقراءة فقط','· Historical copy, read only')}</p>}
   <h1>{t('تقرير فاقد الإنتاج','Production waste report')}</h1>
   <p>{t('تاريخ التنبؤ','Forecast date')} · {run&&new Date(run.issued).toLocaleString(ar?'ar-EG':'en-GB')} · {t('نموذج رقم','Model')} {model?.number}</p>
   <div className="factory-kpis">
    <div>{t('الإنتاج المخطط','Planned production')}<strong><bdi>{output?fmt(output)+' '+kg:'—'}</bdi></strong></div>
    <div>{t('الفاقد المتوقع','Estimated waste')}<strong><bdi>{issued.length?fmt(mass)+' '+kg:'—'}</bdi></strong></div>
    <div>{t('نسبة الفاقد','Waste rate')}<strong><bdi>{output&&issued.length===d.rows.length?rate(mass,output):'—'}</bdi></strong></div>
   </div>
   <h2>{t('ملخص لمدير المصنع','Manager summary')}</h2>
   <p>{t('صدرت توقعات لعدد','Estimates issued')} {issued.length} / {d.rows.length}. {issued.length!==d.rows.length&&t('الإجمالي جزئي. الدفعات بدون توقع غير محسوبة.','Partial total. Withheld batches are excluded.')}</p>
   {biggest&&<p>{t('أكبر كمية فاقد متوقعة في الدفعة','Largest predicted loss')} <bdi>{biggest.label}</bdi> ({fmt(biggest.estimate!)} {kg}). {top&&<>{t('ابدأ بمراجعة أعلى نسبة فاقد','Review the highest waste rate first')} <bdi>{top.label}</bdi> (<bdi>{rate(top.estimate!,top.planned!)}</bdi>).</>}</p>}
   {top&&<p>{t('للفحص قبل التشغيل','Before production')} · <bdi>{top.product} / {top.line}</bdi> — {t('راجع الأوزان وإعدادات الخط مقابل الوصفة المعتمدة. ارتفاع النسبة مؤشر للفحص وليس سببًا مثبتًا.','Check weighing and line settings against the approved recipe. A high rate is a signal, not a confirmed cause.')}</p>}
   <h2>{t('تفاصيل الدفعات','Batch details')}</h2>
   <table><thead><tr>{[t('الدفعة','Batch'),t('الإنتاج','Output')+' ('+kg+')',t('الفاقد','Waste')+' ('+kg+')',t('النسبة','Rate')].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>
    {d.rows.map((r,i)=><tr key={i}><td><bdi>{r.label}</bdi></td><td>{r.planned==null?'—':fmt(r.planned)}</td><td>{r.status==='issued'&&r.estimate!=null?fmt(r.estimate):t('محجوب','Withheld')}</td><td><bdi>{r.status==='issued'&&r.planned&&r.estimate!=null?rate(r.estimate,r.planned):'—'}</bdi></td></tr>)}
   </tbody></table>
   <h2>{t('تكلفة الفاقد','Waste cost')}</h2>
   {costView?<><p>{t('قيمة الخامة','Material')} {values.material} {egp}/{kg} · {t('المعالجة','Handling')} {values.current} {egp}/{kg}</p>
   <p>{t('تكلفة الخامة المتوقعة','Material loss')} {costView.material} + {t('تكلفة المعالجة','Handling cost')} {costView.handling} · <b>{t('الإجمالي التقديري','Estimated total')} {costView.total} {egp}</b></p></>:<p>{t('لم تُحسب التكلفة لهذا التوقع.','No estimate for this forecast.')}</p>}
   <h2>{t('البديل وقرار المراجعة','Alternative and review')}</h2>
   {plan?<><p>{action} · {t('الفاقد المفترض بعد الإجراء','Assumed residual')} {values.residual} {kg} · {t('تكلفة التجربة','Trial cost')} {values.expense} {egp}</p>
   <p>{t('سعر البديل','Alternative rate')} {values.alternative} {egp}/{kg} · {t('السعة','Capacity')} {values.capacity} {kg} · {t('التوزيع المقترح','Proposed split')} {plan.normal_kg} {kg} {t('حالي','current')} / {plan.alternative_kg} {kg} {t('بديل','alternative')}</p>
   <p>{t('أثر تغيير الكمية','Quantity effect')} {plan.prevention_effect} · {t('وفر المعالجة','Handling savings')} {plan.routing_effect} · {t('يُخصم مصروف التجربة مرة واحدة','Trial expense is deducted once')}.</p>
   <p className="paper-total">{t('تكلفة البديل','Alternative cost')} {plan.proposed} {egp} · {Number(plan.saving)<0?t('تكلفة إضافية','Extra cost'):t('وفر محتمل','Potential savings')} {plan.saving.replace(/^-/,'')} {egp}</p>
   {note.trim()&&<p style={{whiteSpace:'pre-wrap'}}>{t('ملاحظة للمناقشة','Review note')} — {note}</p>}</>:<p>{t('مفيش خطة بديلة محسوبة.','No alternative calculated.')}</p>}
   <footer>{t('توقعات للمراجعة فقط. الأسعار والكمية البديلة افتراضات وليست قياسات أو وفرًا محققًا. أي تنفيذ يتطلب موافقة بشرية مستقلة.','Decision support only. User assumptions and forecasts are not measured savings. Separate human approval is required before implementation.')}
    <div>{t('مرجع التنبؤ','Forecast reference')} · <bdi>{d.prediction}</bdi></div></footer>
  </article>
  <Link className="no-print" to="/workspace/analytics">{t('مراجعة الأسعار','Review prices')}</Link>
 </>
}
