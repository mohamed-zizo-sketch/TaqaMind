import {useState,useRef,useEffect} from 'react';
import {ArrowRight,ChartNoAxesCombined,Scale,ClipboardCheck,Info,ChevronDown} from 'lucide-react';
import {taqamindApi,TaqaMindApiError} from '@/api/client';
import {useLiveApi} from '@/app/providers/LiveApiProvider';
import {Link} from 'react-router-dom';
import {useBakerySession} from './useBakerySession';
import type {BakeryReport,PlanInput} from '@/api/bakery';
import './decision.css';

function normalize(v:string){
 return v.trim().replace(/[٠-٩]/g,c=>String(c.charCodeAt(0)-1632)).replace('٫','.');
}
const num=(n:number)=>n.toLocaleString('en-US',{maximumFractionDigits:3});
export function DecisionPanel({data,ar,page}:{data:BakeryReport;ar:boolean;page:string}){
 const t=(a:string,e:string)=>ar?a:e;
 const {session,activeOrgId,activeFactoryId,handleUnauthorized}=useLiveApi();
 const draft=useBakerySession()!;
 const {values,set,cost,answer,setAnswer}=draft;
 const alive=useRef(true);
 useEffect(()=>{alive.current=true;return ()=>{alive.current=false}},[]);
 const [error,setError]=useState('');
 const [busy,setBusy]=useState(false);
 const [checked,setChecked]=useState(false);
 const [review,setReview]=useState(false);
 const eligible=data.rows.filter(r=>r.status==='issued'&&r.estimate!=null&&r.estimate>=0&&r.planned!=null&&r.planned>0);
 const total=eligible.reduce((a,r)=>a+r.estimate!,0);
 const [index,select]=useState(()=>eligible.reduce((k,r,i)=>r.estimate!/r.planned!>eligible[k]!.estimate!/eligible[k]!.planned!?i:k,0));
 const panel=useRef<HTMLDivElement>(null);
 const row=eligible[index];
 const kg=t('كجم','kg'),egp=t('ج.م','EGP');
 const steps=[
 ['weigh',t('مراجعة الوزن والجرعات','Weighing and dosing'),t('قارن الوزن المسجّل بالوصفة المعتمدة وراجع معايرة الميزان قبل تغيير الجرعات.','Check recorded weights against the approved recipe and verify scale calibration before changing doses.')],
 ['changeover',t('مراجعة بدء التشغيل وتغيير المنتج','Start-up and changeovers'),t('افصل قياس فاقد أول دفعة بعد تغيير المنتج وقارنه بدفعات مستقرة من نفس الصنف.','Measure waste on the first batch after changeover separately and compare with stable runs of the same product.')],
 ['handling',t('مراجعة النقل والتعبئة','Transfer and packing'),t('قِس الفاقد قبل النقل وبعده وافصل مرفوضات التعبئة لتحديد مكان الفقد.','Measure losses on both sides of transfer and track packing rejects separately.')]
 ] as const;
 if(!row||eligible.length!==data.rows.length||total<=0)return <p className="bk-error">{t('المقارنة متوقفة. يلزم توقع صالح لكل دفعة وإنتاج موجب.','Comparison withheld. Every batch needs an issued forecast and positive output.')}</p>;
 const fields=[
 ['material',t('قيمة الخامة المفقودة','Lost material value'),egp+' / '+kg],
 ['current',t('معالجة الفاقد حاليًا','Current handling'),egp+' / '+kg],
 ['residual',t('الفاقد بعد الإجراء لكل الدفعات','Total waste after the trial'),kg],
 ['expense',t('تكلفة الإجراء مرة واحدة','One-time trial cost'),egp],
 ['alternative',t('تكلفة المعالجة البديلة','Alternative handling'),egp+' / '+kg],
 ['capacity',t('أقصى سعة للبديل','Alternative capacity'),kg]
 ] as const;
 const invalid=(k:typeof fields[number][0])=>! /^(0|[1-9][0-9]{0,5})(\.[0-9]{1,6})?$/.test(normalize(values[k]))||
 (['residual','current','capacity'].includes(k)&&Number(normalize(values[k]))<=0);
 function change(k:keyof typeof values,v:string){
  if(k==="material"||k==="current")draft.setCost(null);
  draft.edited();draft.setNote("");set({...values,[k]:v});setAnswer(null);setError('');setChecked(false);setReview(false);
 }
 async function run(){
  if(!session||!data.selected||!data.prediction||!activeOrgId||!activeFactoryId||!checked||busy)return;
  setBusy(true);setError('');setAnswer(null);setReview(false);
  try{
   const body:PlanInput={...values,hypothetical:true};
   for(const [k] of fields)body[k]=normalize(values[k]);
   const res=await taqamindApi.scenario(activeOrgId,activeFactoryId,data.selected,data.prediction,session.csrf_token,body,handleUnauthorized,draft.stamp?.revision??0);
   if(res.prediction!==data.prediction||res.status!=='review_only')throw Error();
   if(!alive.current)return;
   if(res.baseline!==cost?.total)throw Error();
   draft.record(res);draft.setNote("");setAnswer(res);
   requestAnimationFrame(()=>panel.current?.focus());
  }catch(e){
   setError(e instanceof TaqaMindApiError&&e.status===429?t('في حساب تاني شغّال. انتظر لحظات وجرّب تاني.','Another calculation is running. Try again shortly.'):e instanceof TaqaMindApiError&&e.status===409?t('تعذرت المقارنة. حدّث الصفحة وراجع آخر حساب محفوظ.','Comparison failed. Refresh and check the latest saved estimate.'):e instanceof TaqaMindApiError&&e.status===422?t('راجع الأرقام. الفاقد المتبقي لازم يكون أكبر من صفر ولا يتجاوز الإنتاج.','Check quantities. Remaining waste must be positive and within planned output.'):t('تعذر التحقق من الخطة. راجع الصلاحيات وحدّث حالة النموذج قبل المحاولة.','Plan unavailable. Check access and refresh the active model before retrying.'));
  }finally{setBusy(false)}
 }
 const signals=[row.raw==null?null:100*row.raw/row.planned!,row.minutes,row.temperature];
 const inputs=(start:number,end:number)=><div className="dp-inputs">{fields.slice(start,end).map(([k,title,unit])=><label key={k}>{title}<span><input required inputMode="decimal" dir="ltr" data-testid={'plan-'+k} autoComplete="off" maxLength={13} value={values[k]} onChange={e=>change(k,e.target.value)} aria-invalid={!!values[k]&&invalid(k)}/><bdi>{unit}</bdi></span>
   {values[k]&&invalid(k)&&<small>{t('راجع الرقم. استخدم حتى ٦ منازل عشرية.','Check value. Use up to 6 decimals.')}</small>}</label>)}</div>;
 async function price(){
  if(!session||!data.selected||!data.prediction||!activeOrgId||!activeFactoryId||busy)return;
  setBusy(true);setError('');
  try{
   const result=await taqamindApi.cost(activeOrgId,activeFactoryId,data.selected,data.prediction,session.csrf_token,normalize(values.material),normalize(values.current),handleUnauthorized,draft.stamp?.revision??0);
   if(result.prediction!==data.prediction)throw Error();
   if(alive.current){draft.record(result);draft.setCost(result);setAnswer(null);draft.setNote("");}
  }catch(e){setError(e instanceof TaqaMindApiError&&e.status===409?t('حدّث الصفحة لمراجعة النسخة المحفوظة قبل الحساب.','Refresh to check the latest saved version.'):t('تعذر حساب التكلفة. راجع الأسعار والصلاحيات.','Cost unavailable. Check rates and access.'))}finally{setBusy(false)}
 }
 const money=(k:string,v:string)=><div className="dp-stat"><span>{k}</span><bdi>{v} {egp}</bdi></div>;
 const next=(path:string,label:string)=><Link data-testid={'go-'+path} className="flow-link" to={'/workspace/'+path}>{label}<ArrowRight size={17} className="rtl:rotate-180"/></Link>;
 const action=steps.find(s=>s[0]===values.action);
 const summary=<div className="factory-kpis">
  <div>{t('الإنتاج المخطط','Planned output')}<strong><bdi>{num(eligible.reduce((sum,r)=>sum+r.planned!,0))} {kg}</bdi></strong></div>
  <div>{t('الفاقد المتوقع','Predicted waste')}<strong><bdi>{num(total)} {kg}</bdi></strong></div>
  <div>{t('عدد الدفعات','Batches')}<strong>{eligible.length}</strong></div>
 </div>;
 if(page!=='ml'&&!data.can_plan)return <p>{t('حسابك لا يملك صلاحية تحليل التكاليف والتخطيط لهذا المصنع.','Your account does not have planning access at this factory.')}</p>;
 if(page==='analytics')return <section className="tm-plan bk-panel">
  <div className="dp-col">
   <div className="dp-cap"><Scale size={18}/>{t('تحليل تكلفة الفاقد','Waste cost analysis')}</div>
   <h2>{t('الفاقد المتوقع هيكلفنا كام؟','What could this waste cost?')}</h2>
   {summary}
   <p>{t('اكتب سعر الكيلو بالجنيه المصري. افصل قيمة الخامة عن مصروف المعالجة عشان ما تحسبش نفس التكلفة مرتين.','Enter EGP per kilogram. Keep lost material separate from handling to avoid counting a cost twice.')}</p>
   <form onSubmit={e=>{e.preventDefault();void price()}}><fieldset disabled={busy}>
    {inputs(0,2)}
    <button data-testid="estimate-cost" disabled={busy||invalid('material')||invalid('current')}>{busy?t('جارٍ الحساب…','Calculating…'):t('احسب التكلفة','Calculate cost')}</button>
   </fieldset></form>
   {error&&<p role="alert">{error}</p>}
  </div>
  <div className="dp-col">
   <h2>{t('تفاصيل التكلفة','Cost breakdown')}</h2>
   {busy?<p role="status">{t('جارٍ حساب وحفظ التكلفة…','Calculating and saving…')}</p>:cost?<div className="dp-answer"  data-testid="cost-result" role="status">
    {money(t('قيمة الخامة المفقودة','Lost material'),cost.material)}
    {money(t('معالجة الفاقد','Waste handling'),cost.handling)}
    <span>{t('إجمالي تقديري','Estimated total')}</span><strong><bdi>{cost.total} {egp}</bdi></strong>
    <p>{t('تقدير بالأسعار اللي أدخلتها لكل الدفعات. لا يشمل الطاقة أو الضرائب.','Estimate for all batches at your rates, excluding energy and taxes.')}</p>
    {next('optimization',t('خطط لمعالجة الفاقد','Plan waste handling'))}
   </div>:<p>{t('أدخل السعرين لعرض قيمة الخامة ومصروف المعالجة والإجمالي. تقدر تحسب التكلفة من غير خطة بديلة.','Enter both rates to see the split and total. No alternative plan is required.')}</p>}
   {next('reports',t('معاينة التقرير','Preview report'))}
  </div>
 </section>;
 if(page==='optimization')return <section className="tm-plan bk-panel">
   <div className="dp-col">
    <div className="dp-cap"><Scale size={18}/>{t('تخطيط معالجة الفاقد','Waste handling plan')}</div>
    <h2>{t('إزاي نوزّع الفاقد بأقل تكلفة؟','How should we split the waste?')}</h2>
    {summary}
    <p>{t('الخطط المتاحة تخص معالجة فاقد المخبز. جدولة الماكينات والورديات غير متاحة في النسخة دي.','This tool plans bakery waste handling. Machine and shift scheduling are unavailable in this profile.')}</p>
    {cost&&money(t('تكلفة الخطة الحالية','Current plan cost'),cost.total)}
    {next('analytics',cost?t('تعديل الأسعار','Edit rates'):t('إدخال تكلفة الخامة والمعالجة','Enter material and handling rates'))}
    {answer&&<div className="dp-answer" ref={panel} tabIndex={-1} data-testid="plan-result">
     <h3>{t('توزيع مقترح للمراجعة','Proposed allocation')}</h3>
     <div className="dp-stat">{t('الطريقة الحالية','Current method')}<bdi>{answer.normal_kg} {kg}</bdi></div>
     <div className="dp-stat">{t('البديل','Alternative')}<bdi>{answer.alternative_kg} {kg}</bdi></div>
     <p>{t('تمت المقارنة ضمن السعة المحددة. لا يوجد أمر تشغيل.','Optimized within your capacity limit. No work order was issued.')}</p>
     {next('decisions',t('راجع القرار والوفر','Review decision and savings'))}
    </div>}
   </div>
   <div className="dp-col"><h2>{t('حدود التجربة','Trial assumptions')}</h2>
    {cost?<form onSubmit={e=>{e.preventDefault();void run()}}>
   <fieldset disabled={busy}>
   <label>{t('إجراء عايز تختبره','Trial to assess')}<select required data-testid="plan-action" value={values.action} onChange={e=>change('action',e.target.value)}><option value="">{t('اختار إجراء للمراجعة','Choose a trial')}</option>{steps.map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
   {values.action&&<p className="dp-tip">{steps.find(s=>s[0]===values.action)?.[2]}</p>}
   {inputs(2,6)}
   <p>{t('الفاقد بعد الإجراء فرضية منك. لو هتغيّر المعالجة فقط، اكتب نفس الفاقد المتوقع. أدخل صفر في تكلفة الإجراء لو مفيش مصروف إضافي.','Remaining waste is your assumption. For handling changes only, enter the current forecast. Enter zero if there is no extra trial cost.')}</p>
   <label className="dp-check"><input type="checkbox" data-testid="plan-confirm" checked={checked} onChange={e=>setChecked(e.target.checked)}/>{t('دي مقارنة افتراضية لنفس الإنتاج، والبديل مناسب لنوع الفاقد. مفيش تنفيذ تلقائي.','This is a hypothetical comparison for the same output. The alternative is compatible with this waste. No automatic execution.')}</label>
   <button data-testid="compare-plan" disabled={busy||!checked||!values.action||fields.some(([k])=>invalid(k))}>{busy?t('بنقارن البدائل…','Comparing…'):t('قارن التكلفة والوفر','Compare costs and savings')}<ArrowRight size={18} className="rtl:rotate-180"/></button>
   </fieldset>
  </form>:<p>{t('محتاج تكلفة حالية لنفس التوقع قبل تشغيل المقارنة.','First calculate the cost of this forecast.')}</p>}
    {error&&<p role="alert">{error}</p>}
   </div>
 </section>;
 if(page==='decisions')return <section className="tm-plan bk-panel">
   <div className="dp-col"><h2>{t('مراجعة البدائل','Review the options')}</h2>
    {summary}
    {cost?money(t('التكلفة الحالية','Current cost'),cost.total):next('analytics',t('احسب التكلفة أولًا','Calculate cost first'))}
    {answer&&action?<><h3>{action[1]}</h3><p>{action[2]}</p>
     <p>{t('الكمية المتبقية افتراض منك وليست نتيجة مضمونة.','The residual is your assumption, not a guaranteed outcome.')}</p>
     <div className="dp-stat">{t('الفاقد المفترض','Assumed waste')}<bdi>{values.residual} {kg}</bdi></div>
     <div className="dp-stat">{t('حالي / بديل','Current / alternative')}<bdi>{answer.normal_kg} / {answer.alternative_kg} {kg}</bdi></div>
     <label>{t('ملاحظة للمراجعة في التقرير','Review note for the report')}<textarea maxLength={450} rows={4} value={draft.note} data-testid="decision-note" onChange={e=>draft.editNote(e.target.value)}/></label>
     <p>{t('الملاحظة للمناقشة فقط. مفيش اعتماد تشغيلي أو تنفيذ.','Discussion only. No operational approval or execution.')}</p></>:<p>{t('لسه مفيش بديل محسوب لهذا التوقع.','No plan has been calculated for this forecast.')}</p>}
    {cost&&next('optimization',t('مراجعة خطة المعالجة','Review handling plan'))}
    {next('reports',t('افتح تقرير المدير','Open manager report'))}
   </div>
   {answer&&<div className="dp-answer" tabIndex={-1} ref={panel} data-testid="decision-result">
    <div className="dp-cap"><Info size={18}/>{t('تقدير مشروط · بانتظار مراجعة بشرية','Scenario only · Pending human review')}</div>
    <h3>{Number(answer.saving)>0?t('وفر محتمل','Potential savings'):Number(answer.saving)<0?t('تكلفة إضافية','Additional cost'):t('لا يوجد فرق في التكلفة','No cost difference')}</h3>
    <strong data-testid="plan-saving"><bdi>{answer.saving.replace(/^-/,'')} {egp}</bdi></strong>
    <div className="dp-cost-bars">{[answer.baseline,answer.proposed].map((v,i)=><div key={i}>
      <span>{i?t('مع البديل','Trial plan'):t('حاليًا','Current plan')}</span>
      <span aria-hidden="true"><i style={{width:(100*Number(v)/Math.max(0.01,Number(answer.baseline),Number(answer.proposed)))+'%'}}/></span>
      <bdi>{v} {egp}</bdi>
    </div>)}</div>
    {[[t('أثر تغير كمية الفاقد','Quantity effect'),answer.prevention_effect],[t('وفر تغيير المعالجة','Handling savings'),answer.routing_effect],[t('يُخصم مقابل التجربة','Trial expense deducted'),normalize(values.expense)]].map(([k,v])=><div className="dp-stat" key={k}>{k}<bdi>{v} {egp}</bdi></div>)}
    <p>{t('التكلفة المقترحة تشمل تكلفة الإجراء. قد تختلف المجاميع بقرش بسبب التقريب.','Trial cost is included. Rounding may cause a one-piastre difference.')}</p>
    <p>{t('التوزيع المقترح للفاقد المتبقي','Suggested handling split')}<br/>{t('الطريقة الحالية','Current')} <bdi>{answer.normal_kg} {kg}</bdi> · {t('البديل','Alternative')} <bdi>{answer.alternative_kg} {kg}</bdi></p>
    <p>{t('البديل الأقل تكلفة لا يعني تقليل الفاقد. الوفر مش محقق وبيعتمد على افتراضاتك.','Cheaper handling alone does not reduce waste. Savings depend on your assumptions and have not been realized.')}</p>
    <button type="button" aria-expanded={review} onClick={()=>setReview(!review)}><ClipboardCheck size={18}/>{t('خطوات المراجعة قبل التنفيذ','Review before implementation')}<ChevronDown size={16}/></button>
    {review&&<p>{t('راجع الأرقام مع مسؤول التكلفة، واطلب موافقة مسؤول التشغيل خارج النظام، وقارن الفاقد الفعلي في تجربة محدودة بنفس حجم الإنتاج.','Check costs with finance, obtain separate operational approval outside this tool, then measure a small trial at equal output.')}</p>}
    <details><summary>{t('تفاصيل الحساب','Calculation details')}</summary><p>HiGHS · FB-OR01 · BA · CEI<br/>{answer.dependency}<br/>{answer.comparison}</p></details>
  </div>}
 </section>;
 return <section id="decision" className="tm-plan bk-panel checks-only" data-testid="decision-panel">
  <div className="dp-col">
  <div className="dp-cap"><ChartNoAxesCombined size={19}/>{t('دعم القرار · مخبوزات','Bakery  /  Decision support')}</div>
  <h2>{t('فين نبدأ نقلّل الفاقد؟','Where can we reduce waste?')}</h2>
  <p>{t('بدأنا بأعلى نسبة فاقد من الإنتاج المخطط، عشان حجم الدفعة ما يضللكش.','Start with the highest waste rate so larger batches don’t skew the comparison.')}</p>
  <label>{t('دفعة للفحص','Batch to inspect')}<select value={index} onChange={e=>select(Number(e.target.value))}>{eligible.map((r,i)=><option key={i} value={i}>{r.label} · {num(100*r.estimate!/r.planned!)}%</option>)}</select></label>
  <div className="dp-context"><bdi>{row.product} · {row.line}</bdi> · {t('دفعات تدريب من نفس المنتج والخط','Training batches for this product and line')} <strong>{row.peers}</strong></div>
  <table><thead><tr><th>{t('مؤشر للمراجعة','Check')}</th><th>{t('الخطة','Plan')}</th><th>{t('الوسيط السابق','Past median')}</th></tr></thead>
   <tbody>{[t('خامات لكل ١٠٠ كجم','Inputs per 100 kg'),t('المدة بالدقائق','Time in minutes'),t('الحرارة °م','Temperature °C')].map((s,i)=><tr key={s}><td>{s}</td>{[signals[i],row.medians[i]].map((v,j)=><td key={j}><bdi>{v==null?'—':num(v)}</bdi></td>)}</tr>)}</tbody>
  </table>
  <p>{row.peers<5?t('أقل من خمس دفعات مماثلة. حجبنا المقارنة.','Fewer than five comparable batches. Median withheld.'):t('الاختلافات مؤشرات للفحص، مش إثبات لسبب الفاقد. راجع الوصفة وسجل الخط قبل أي تغيير.','Differences are clues, not proof of cause. Check the recipe and line log before any change.')}</p>
  <div className="dp-guide">
    <strong>{t('نسبة الفاقد من الإنتاج المخطط','Waste as a share of planned output')}</strong>
    {eligible.map((r,i)=><button type="button" aria-pressed={index===i} key={i} onClick={()=>select(i)}>
      <bdi>{r.label}</bdi><bdi>{num(100*r.estimate!/r.planned!)}%</bdi>
      <span aria-hidden="true" style={{width:(100*r.estimate!/r.planned!/Math.max(...eligible.map(s=>s.estimate!/s.planned!)))+'%'}}/>
    </button>)}
  </div>
  </div>
  <div className="dp-col">{data.can_plan&&next('analytics',t('انتقل لتحليل التكلفة','Open Business Analytics'))}{next('reports',t('عرض التقرير','View report'))}</div>
 </section>
}