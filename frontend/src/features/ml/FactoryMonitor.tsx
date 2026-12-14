import { useEffect, useState } from 'react';
import { Activity, ChevronDown, RefreshCw, Sparkles } from 'lucide-react';
import { taqamindApi } from '@/api/client';
import './monitor.css';

type State='insufficient'|'bias'|'noise'|'local'|'mix'|'stable'|'warning';
type Tier='high'|'moderate'|'low'|'blocked'|'recalibrate'|'unknown';
export type MonitorData={
  runs:number;more:boolean;snapshots:number;batches:number;models:number;duplicates:number;measured:number;exercises:number;
  paired:number;official:number;shadow:number;mae:(number|null)[];levels:Record<Tier,number>;asOf:string;version:string;
  investigation:Investigation;
  drift:{warnings:Signal[];checks:{line:number;shift:number};samples:number;days:number;state:State;bias:number|null;mix:boolean;alerts:{dim:'product'|'line'|'shift';value:string;window:number;n:number;pp:number}[]}
};
type Props={org:string;factory:string;ar:boolean;unauthorized:()=>void};
export function FactoryMonitor({org,factory,ar,unauthorized}:Props){
 const [open,show]=useState(false);
 const [tick,refresh]=useState(0);
 const [snapshot,save]=useState<{tick:number;value:MonitorData|null}>();
 const t=(a:string,b:string)=>ar?a:b;
 useEffect(()=>{
   if(!open)return;
   const changed=()=>refresh(v=>v+1);
   window.addEventListener('performance-updated',changed);
   let current=true;
   taqamindApi.factoryMonitor(org,factory,unauthorized).then(value=>{if(current)save({tick,value})})
     .catch(()=>{if(current)save({tick,value:null})});
   return ()=>{current=false;window.removeEventListener('performance-updated',changed)};
 },[open,tick,org,factory,unauthorized]);
 const d=snapshot?.tick===tick?snapshot.value:undefined;
 const names:Record<Tier,string>={high:t('عالية','High'),moderate:t('متوسطة','Moderate'),low:t('منخفضة','Low'),unknown:t('قياسات غير كافية','Unrated'),blocked:t('محجوبة','Blocked'),recalibrate:t('تحتاج معايرة','Recalibrate')};
 const states:Record<State,string>={insufficient:t('لسه محتاجين قياسات','Waiting for measurements'),stable:t('لم نرصد انحرافًا','No drift signal'),mix:t('مزيج المنتجات اتغيّر','Product mix changed'),bias:t('انحياز عام','Factory bias'),warning:t('بوادر انحياز','Early bias warning'),noise:t('تباين كبير في الأخطاء','High error dispersion'),local:t('انحراف في مجموعات محددة','Localized drift')};
 const dims={product:t('المنتج','Product'),line:t('الخط','Line'),shift:t('الوردية','Shift')};
 return <section className="bk-panel fm" data-testid="factory-monitor" aria-labelledby="fm-heading">
  <div className="bk-line"><div><h2 id="fm-heading"><Activity aria-hidden size={19}/> {t('أداء المصنع','Factory performance')}</h2>
  <p>{t('كل التوقعات المراقبة في المصنع الحالي · تجريبي للقراءة فقط','Monitored forecasts across this factory · Read-only lab')}</p></div>
  <button data-testid="fm-toggle" aria-expanded={open} onClick={()=>{if(!open)refresh(v=>v+1);show(!open)}}>{open?t('إخفاء التفاصيل','Collapse'):t('عرض لوحة المتابعة','View dashboard')} <ChevronDown size={16} aria-hidden/></button></div>
  {open&&(d===undefined?<p role="status">{t('بنراجع السجلات…','Checking records…')}</p>:<>
   {!d?<p role="alert">{t('تعذّر التحقق من البيانات. حاول التحديث.','Cannot verify the records. Try refreshing.')}</p>:<>
    <div className="fm-grid" data-testid="fm-summary">{[
     [t('التوقعات المراقبة','Runs tracked'),d.snapshots+' / '+d.runs+(d.more?'+':'')],
     [t('دفعات فريدة','Unique batches'),d.batches],
     [t('توقعات أساسية','Original estimates'),d.official],
     [t('توقعات تجريبية','Shadow estimates'),d.shadow]
    ].map(([k,v])=><div key={k}><span>{k}</span><strong dir="ltr">{v}</strong></div>)}</div>
    <EarlyWarning d={d} ar={ar}/>
    <InvestigationPanel r={d.investigation} ar={ar}/>
    <div className="fm-cols"><div>
     <h3>{t('الثقة الحالية للنموذج التجريبي','Current shadow confidence')}</h3>
     {(Object.keys(names) as Tier[]).map(k=><div className="fm-tier" key={k}><span>{names[k]}</span><span aria-hidden><i style={{width:(100*d.levels[k]/Math.max(1,d.batches))+'%'}}/></span><b>{d.levels[k]}</b></div>)}
     <p>{t('المحجوبة تشمل الدفعات خارج نطاق التجربة أو بلا تقدير. المستوى الحالي لا يغيّر التوقع الأصلي.','Blocked includes unsupported or withheld batches. Current bands never change the original forecast.')}</p>
    </div><div className="bk-highlight" data-testid="fm-drift">
     <p>{t('مراقبة الانحراف · آخر ٣ أيام مكتملة بتوقيت UTC','Drift · Last 3 complete UTC days')}</p>
     <h3>{states[d.drift.state]}</h3>
     <p>{t('مقارنات مؤهلة','Eligible pairs')} · {d.drift.samples} · {d.drift.days}/3 {t('أيام','days')}</p>
     {d.drift.state==='insufficient'?<p>{t('افتح التوقع قبل الإنتاج وسجّل الفاقد الفعلي بعده. نحتاج 45 مقارنة على الأقل موزعة على الأيام الثلاثة، منها 12 على الأقل في آخر يوم.','Open forecasts before production and log actual waste afterwards. We need at least 45 pairs across all three days, including 12 on the last day.')}</p>:<>
      <p>{t('انحياز الفاقد كنسبة من الإنتاج المخطط بالنقاط المئوية','Waste bias in percentage points of planned output')} · <bdi>{d.drift.bias}</bdi></p>
      {d.drift.mix&&<p>{states.mix}</p>}
      {d.drift.alerts.map(a=><p key={a.dim+a.value}>{dims[a.dim]} <bdi>{a.value}</bdi> · <bdi>{a.pp} pp</bdi> · {a.n} {t('دفعة خلال','batches in')} {a.window} {t('أيام','days')}</p>)}
      <p>{t('القيمة الموجبة تعني فاقدًا أعلى من المتوقع. راجع الوزن والوحدة قبل اتخاذ قرار.','Positive gaps mean higher waste than expected. Check weights and units first.')}</p>
     </>}
     <button className="fm-ask" data-testid="fm-ask" onClick={()=>window.dispatchEvent(new Event('ask-factory-monitor'))}><Sparkles aria-hidden size={16}/>{t('اسأل المساعد عن الثقة والانحراف','Ask Copilot about confidence & drift')}</button>
    </div></div>
    <div><h3>{t('متوسط الخطأ المطلق على نفس الدفعات','Mean absolute error on matched batches')} · {d.paired}</h3>
    <p>{d.paired?t('الأساسي','Original')+' '+d.mae[0]+' kg · '+t('التجريبي','Shadow')+' '+d.mae[1]+' kg':t('لا توجد مقارنة مؤهلة حتى الآن.','No eligible comparison yet.')}</p>
    <p>{t('أوزان مُبلّغ عنها','Reported weights')} {d.measured} · {t('تمارين مستبعدة','Exercises excluded')} {d.exercises} · {t('تكرارات مستبعدة','Duplicates excluded')} {d.duplicates} · {t('نماذج أساسية','Original models')} {d.models}</p>
    <p>{t('نحسب أول توقع مراقب لكل رقم دفعة ضمن آخر 100 تشغيل. نقارن فقط الدفعات الجديدة ذات التقديرين والوزن المبلّغ عنه في التوقيت الصحيح.','First monitored forecast per batch ID within the latest 100 runs. Only new batches with both estimates and timely self-reported weights qualify.')}</p></div>
   </>}
   <div className="bk-line"><span>{d&&<bdi>{d.version} · {new Date(d.asOf).toLocaleString(ar?'ar-EG':'en-GB')}</bdi>}</span><button data-testid="fm-refresh" onClick={()=>refresh(v=>v+1)}><RefreshCw aria-hidden size={15}/>{t('تحديث','Refresh')}</button></div>
  </>)}
 </section>;
}

type Signal={dim:'line'|'shift';value:string;severity:'watch'|'alert';n:number;peers:number;pp:number;gap:number;aligned:number;streak:number};
function EarlyWarning({d,ar}:{d:MonitorData;ar:boolean}){
 const t=(a:string,b:string)=>ar?a:b;
 const [filter,select]=useState<'all'|'line'|'shift'>('all');
 const {checks,warnings,state}=d.drift;
 const visible=warnings.filter(w=>filter==='all'||w.dim===filter);
 const count=filter==='all'?checks.line+checks.shift:checks[filter];
 const names={all:t('الكل','All'),line:t('الخطوط','Lines'),shift:t('الورديات','Shifts')};
 const signed=(v:number)=>(v>0?'+':'')+v;
 return <section className="ew" data-testid="early-warning" aria-labelledby="ew-title">
   <div className="bk-line"><h3 id="ew-title">{t('الإنذار المبكر · الخطوط والورديات','Early warning · Lines & shifts')}</h3>
    <div className="ew-filters">{(['all','line','shift'] as const).map(k=><button type="button" key={k} aria-pressed={filter===k} data-testid={'ew-'+k} onClick={()=>select(k)}>{names[k]}</button>)}</div></div>
   <p>{t('آخر ٣ أيام مكتملة بتوقيت UTC · حدّث اللوحة لقراءة أحدث القياسات.','Last 3 complete UTC days · Refresh to check the latest readings.')}</p>
   <div role="status" data-testid="ew-status">{state==='insufficient'?t('القياسات لسه غير كافية. ما نقدرش نحكم على الخطوط أو الورديات.','Not enough measurements to assess lines or shifts.'):!count?t('لا توجد مجموعات بعدد كافٍ للمقارنة.','No groups have enough data for comparison.'):t('مجموعات قابلة للمقارنة','Comparable groups')+' '+count+' · '+t('تنبيهات','Signals')+' '+visible.length}</div>
   {visible.map(w=><article key={w.dim+w.value} data-testid="ew-card">
    <div className="bk-line"><strong>{w.dim==='line'?t('خط','Line'):t('وردية','Shift')} <bdi>{w.value}</bdi></strong>
    <b>{w.severity==='alert'?t('انحراف · راجع الآن','Drift · Review now'):t('متابعة مبكرة','Early watch')}</b></div>
    <p>{t('وسيط الفاقد المسجل ناقص التجريبي كنسبة من الإنتاج المخطط','Median reported minus shadow waste as a share of planned output')} <bdi>{signed(w.pp)}</bdi> {t('نقطة مئوية','pp')} · {t('الفرق عن باقي المجموعة','Gap vs peers')} <bdi>{signed(w.gap)}</bdi> {t('نقطة مئوية','pp')}</p>
    <p>{t('دفعات في نفس الاتجاه','Aligned batches')} <bdi>{w.aligned}/{w.n}</bdi> · {t('دفعات المقارنة','Peer batches')} {w.peers} · {t('نوافذ متتالية','Consecutive windows')} <bdi>{w.streak}/3</bdi></p>
    <strong>{w.dim==='line'?t('قارن نفس المنتج على خط آخر وراجع سجلات الوزن والمعايرة وتغيير المنتج.','Compare the same product on another line. Review weighing, calibration and changeovers.'):t('قارن نفس الخط والمنتج في وردية تانية وراجع التسليم وتوقيت الوزن.','Compare shifts on the same line and product. Check handovers and weighing times.')}</strong>
   </article>)}
   <details><summary>{t('إمتى بيظهر التنبيه؟','What triggers a signal?')}</summary>
    <p>{t('بعد استيفاء شروط قياسات المصنع، نقارن 10 دفعات على الأقل بـ24 دفعة أخرى على الأقل. لازم 65% من الدفعات تتخطى 0.2 نقطة مئوية في اتجاه الفرق. المتابعة تبدأ عند فرق مطلق 0.35 نقطة عن التوقع و0.40 عن الباقي، والانحراف عند 0.50 و0.55. النوافذ متداخلة.','After the factory check, we compare at least 10 batches with at least 24 peers. At least 65% must exceed 0.2 percentage points in the direction of the gap. Watch starts at absolute gaps of 0.35 pp from shadow and 0.40 pp from peers. Drift requires 0.50 and 0.55 pp. Windows overlap.')}</p>
   </details>
   <p>{t('الإشارة لا تثبت السبب. راجع البيانات قبل أي قرار.','A signal does not establish cause. Check the records before acting.')}</p>
   <button type="button" data-testid="ew-ask" onClick={()=>window.dispatchEvent(new CustomEvent('ask-factory-monitor',{detail:filter}))}><Sparkles size={16} aria-hidden/>{t('اشرح التنبيهات والإجراءات','Explain signals & next steps')}</button>
 </section>
}

type Lead={dim:'line'|'shift'|'product';value:string;n:number;peers:number;aligned:number;pp:number;dates:number;kg:string;priced:number;egp:string|null};
type Investigation={samples:number;priced:number;checks:number;findings:Lead[];days:number;order:'egp'|'kg'};
function InvestigationPanel({r,ar}:{r:Investigation;ar:boolean}){
 const t=(a:string,b:string)=>ar?a:b;
 const names={line:t('خط','Line'),shift:t('وردية','Shift'),product:t('منتج','Product')};
 const steps={
  line:t('قارن نفس المنتج والوردية بين الخطوط. راجع معايرة الميزان وسجلات التوقف والفاقد وقت تغيير المنتج.','Compare lines for the same product and shift. Review scale calibration, stoppages and changeover waste.'),
  shift:t('قارن الورديات لنفس الخط والمنتج. راجع تسليم الوردية وتوقيت تسجيل الأوزان.','Compare shifts on the same line and product. Check handovers and weighing times.'),
  product:t('قارن المنتجات على نفس الخط والوردية. راجع مواصفات الخامات وأوزان الوصفة وسجلات الرفض.','Compare products on the same line and shift. Review ingredient specifications, recipe weights and rejection logs.')
 };
 return <section className="ew rca" data-testid="investigation" aria-labelledby="rca-heading">
  <h3 id="rca-heading">{t('زيادة الفاقد · نبدأ التحقيق منين؟','Excess waste · Where to investigate first')}</h3>
  <p>{t('آخر 28 يوم مكتمل بتوقيت UTC','Last 28 complete UTC days')} · {r.samples} {t('دفعة مؤهلة','eligible batches')} · {r.priced} {t('بسعر متاح','priced')} · {r.checks} {t('مجموعات قابلة للمقارنة','comparable groups')}</p>
  <div role="status" data-testid="rca-status">{!r.checks?t('محتاجين قياسات فعلية ودفعات مماثلة قبل ترتيب الأولويات.','Record actual waste and collect comparable batches before ranking leads.'):!r.findings.length?t('لا توجد زيادة محلية تستوفي شروط التحقيق. راجع الاتجاه العام أيضًا.','No group passed the investigation thresholds. Check factory-wide trends too.'):r.order==='egp'?t('الأولوية حسب التكلفة التقديرية','Ranked by estimated cost'):t('الأولوية حسب الكمية لعدم اكتمال الأسعار','Ranked by quantity because some rates are missing')}</div>
  {r.findings.map((a,i)=><article key={a.dim+a.value} data-testid="rca-lead">
    <div className="bk-line"><strong>{i+1} · {names[a.dim]} <bdi>{a.value}</bdi></strong>
     <bdi className="rca-cost">{a.egp===null?t('تكلفة غير متاحة','Cost unavailable'):a.egp+' EGP'}</bdi></div>
    <div>{t('صافي الفاقد فوق التوقع التجريبي','Net excess over shadow forecast')} · <bdi>{a.kg} kg</bdi></div>
    <p>{t('وسيط فرق الفاقد أعلى من المقارنة بمقدار','Median gap above comparable batches')} <bdi>{a.pp}</bdi> {t('نقطة مئوية من الإنتاج المخطط','percentage points of planned output')} · <bdi>{a.aligned}/{a.n}</bdi> {t('دفعة في نفس الاتجاه','aligned batches')} · {a.peers} {t('دفعة مقارنة','peer batches')} · {a.dates} {t('أيام','days')}</p>
    <strong>{steps[a.dim]}</strong>
    {a.egp===null&&<p>{t('راجع أسعار الخامة والمعالجة في تقديرات التكلفة للتوقعات المعنية. دفعات بسعر متاح','Check material and handling rates in Cost estimates for these forecasts. Priced batches')} <bdi>{a.priced}/{a.n}</bdi></p>}
  </article>)}
  <p>{t('دي مؤشرات للتحقيق، والسبب محتاج تحقق. الدفعة قد تظهر في أكثر من مجموعة. ما تجمعش التكاليف ولا تعتبرها وفرًا محققًا.','These leads require verification. Groups can overlap. Do not add their costs or treat them as savings.')}</p>
  <details><summary>{t('إزاي حددنا الأولويات؟','How are leads selected?')}</summary>
   <p>{t('نحتاج 45 دفعة مؤهلة. بنقارن الخط أو الوردية أو المنتج مع تثبيت العاملين التانيين، وبنحسب فرق الفاقد عن التجريبي كنسبة من الإنتاج المخطط. نحتاج 10 دفعات على يومين على الأقل و24 دفعة مقارنة، و3 دفعات مقارنة لكل تركيبة. لازم وسيط الفارق يبلغ 0.4 نقطة مئوية على الأقل، و65% من الدفعات تتجاوز 0.2 نقطة.','At least 45 eligible batches. We compare each factor holding the other two fixed, using reported minus shadow waste divided by planned kg. At least 10 batches over two days, 24 peers and three peers per combination. Median peer gap must reach 0.4 percentage points and 65% of batches must exceed 0.2 points.')}</p>
   <p>{t('بنضرب فرق الكيلو لكل دفعة عن التجريبي في آخر سعر خامة ومعالجة حالي محفوظ لنفس التوقع، وبنجمع الفروق الموجبة والسالبة. لو سعر ناقص ما بنعرضش إجمالي للمجموعة.','Each signed kg difference from shadow uses the latest saved material plus current handling rate for its forecast. Positive and negative costs offset. Missing rates suppress the group total.')}</p>
  </details>
  <button type="button" className="fm-ask" data-testid="rca-ask" onClick={()=>window.dispatchEvent(new CustomEvent('ask-factory-monitor',{detail:'rca'}))}><Sparkles size={16} aria-hidden/>{t('اشرح أسباب الزيادة والتكلفة','Explain excess waste and cost')}</button>
 </section>
}

