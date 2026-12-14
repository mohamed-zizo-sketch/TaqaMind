import type { BakeryReport } from '@/api/bakery';
import './bakery.css';

type Props = { data: BakeryReport; ar: boolean };
function fmt(x:number|null|undefined,places=3) {
  return x==null?'—':x.toLocaleString('en-US',{maximumFractionDigits:places});
}
export function Evaluation({data:d,ar}:Props) {
  const t=(a:string,b:string)=>ar?a:b;
  const mae=d.metrics.mae, ref=d.baseline.mae;
  return <section className="bk-panel" data-testid="live-model-card">
    <div className="bk-line"><h2>{t('جودة النموذج','Model evaluation')}</h2>
      <span>{t('اختبار زمني','Temporal test')}</span></div>
    <p>{d.counts[0]} {t('تدريب','training')} · {d.counts[1]} {t('تحقق','validation')} · {d.counts[2]} {t('اختبار','test')}</p>
    <div className="bk-highlight">
      <span>{t('متوسط الخطأ المطلق لكل دفعة','Mean absolute error per batch')}</span>
      <strong dir="ltr">{fmt(mae)} kg</strong>
      <p>{mae!=null&&ref!=null&&mae<ref?t('الخطأ أقل من خط الأساس في عينة الاختبار. راجع النتائج على بيانات مستقلة قبل أي استخدام تشغيلي.','Lower error than the baseline on this test sample. Validate on independent data before operational use.'):t('راجع البيانات قبل الاعتماد. لا يوجد تحسن مؤكد على خط الأساس.','Review before approval. Improvement over the baseline is unconfirmed.')}</p>
    </div>
    <table><thead><tr><th>{t('المقياس','Metric')}</th><th>{t('خط الأساس','Baseline')}</th><th>{t('النموذج','Model')}</th></tr></thead>
      <tbody>{['mae','rmse','wape','r2'].map((k,i)=><tr key={k}>
        <th scope="row">{['MAE','RMSE','WAPE','R²'][i]}</th>
        {[d.baseline,d.metrics].map((m,j)=><td key={j}><bdi>{m[k]==null?'—':k==='wape'?fmt(m[k]*100,2)+'%':fmt(m[k],i===3?5:3)+(i<2?' kg':'')}</bdi></td>)}
      </tr>)}</tbody>
    </table>
    <details><summary>{t('كيف أقرأ الأرقام؟','What do these numbers mean?')}</summary>
      <p>{t('MAE متوسط حجم الخطأ. RMSE يعطي الأخطاء الكبيرة وزنًا أكبر. WAPE مجموع الأخطاء المطلقة نسبةً لمجموع القيم الفعلية. الأقل أفضل للثلاثة. R² يقيس التباين المفسّر، والقيمة الأقرب إلى ١ أفضل.','MAE is typical absolute error. RMSE gives larger misses more weight. WAPE compares total absolute error with actual volume. Lower is better for all three. R² measures explained variation, with 1 the best fit.')}</p>
    </details>
  </section>
}

export function Results({data:d,ar,choose,disabled}:Props & {choose:(id:string)=>void;disabled:boolean}) {
  const t=(a:string,b:string)=>ar?a:b;
  const issued=d.rows.filter(r=>r.estimate!==null);
  const total=issued.reduce((sum,r)=>sum+(r.estimate as number),0);
  const all=issued.length===d.rows.length;
  const planned=d.rows.every(r=>r.planned!==null&&r.planned>0)?d.rows.reduce((s,r)=>s+(r.planned as number),0):null;
  const max=Math.max(0.001,...d.rows.flatMap(r=>[r.estimate??0,r.historical??0]));
  const fresh=d.rows.filter(r=>r.new_observation).length;
  const largest=issued.reduce<typeof issued[number]|undefined>((best,r)=>!best||r.estimate!>best.estimate!?r:best,undefined);
  const smallest=issued.reduce<typeof issued[number]|undefined>((best,r)=>!best||r.estimate!<best.estimate!?r:best,undefined);
  return <section className="bk-panel" data-testid="live-prediction-results">
    <div className="bk-line"><h2>{t('توقعات الفاقد','Waste forecast')}</h2>
      <span>{t('نتائج منشورة','Published results')}</span></div>
    <label>{t('عملية التنبؤ','Saved prediction')}
      <select value={d.prediction??''} disabled={disabled} onChange={e=>choose(e.target.value)}>
        {d.runs.map((r,i)=><option key={r.id} value={r.id}>{'#'+(d.runs.length-i)} · {new Date(r.issued).toLocaleString(ar?'ar-EG':'en-GB')} · {r.count} {t('دفعات','batches')}</option>)}
      </select>
    </label>
    <div className="bk-highlight">
      <span>{all?t('إجمالي الفاقد المتوقع','Total predicted waste'):t('التوقعات الصادرة فقط','Issued estimates only')}</span>
      <strong dir="ltr">{issued.length?fmt(total)+' kg':'—'}</strong>
      <p>{issued.length} / {d.rows.length} {t('دفعات لها توقع','batches estimated')}{planned&&all?' · '+fmt(100*total/planned,2)+'% '+t('من الإنتاج المخطط','of planned output'):''}</p>
      {planned!=null&&<p>{t('إجمالي الإنتاج المخطط','Planned output')} · <bdi>{fmt(planned)} kg</bdi></p>}
      {largest&&<p>{t('راجع أولًا الدفعة ذات أعلى فاقد متوقع','Review the largest predicted loss first')} · <bdi>{largest.label} · {fmt(largest.estimate)} kg</bdi></p>}
      {smallest&&smallest!==largest&&<p>{t('أقل فاقد متوقع','Lowest predicted waste')} · <bdi>{smallest.label} · {fmt(smallest.estimate)} kg</bdi></p>}
    </div>
    <div className="bk-line"><strong>{t('مقارنة الدفعات بالكيلوجرام','Batch comparison in kg')}</strong>
      <span><i className="bk-dot"/> {t('متوقع','Predicted')} <i className="bk-dot history"/> {t('تاريخي','Historical')}</span></div>
    {fresh>0&&<p role="note" data-testid="new-batch-count">{t('دفعات جديدة','New batches')} · {fresh} / {d.rows.length} — {t('التوقع تقديري. مفيش قياس سابق للدفعة الجديدة.','Estimates only. New batches have no previous measurement.')}</p>}
    <div className="bk-chart">{d.rows.map((r,i)=><div className="bk-row" key={i}>
      <div><bdi>{r.label}</bdi><div className="bk-origin">{r.new_observation?t('دفعة جديدة','New batch'):t('دفعة سابقة','Past batch')}</div></div>
      <div>{(r.new_observation?[r.estimate]:[r.estimate,r.historical]).map((v,j)=><div className="bk-series" key={j}>
        <div aria-hidden="true">{v!=null&&v>=0&&<div className={j?'history':'forecast'} style={{width:(100*v/max)+'%'}}/>}</div>
        <span className="sr-only">{j?t('تاريخي','Historical'):t('متوقع','Predicted')}</span>
        <bdi>{v==null&&!j?(r.status==='abstained'?t('امتناع','Abstained'):t('للمراجعة','Review')):fmt(v)}</bdi>
      </div>)}</div>
    </div>)}</div>
    <p>{t('مقارنة مع سجلات التدريب المطابقة فقط. الشرطة تعني عدم توفر قيمة. هذه ليست نتيجة اختبار مستقل أو وفرًا ماليًا.','Historical values require an exact training record match. A dash means unavailable. This comparison does not measure independent test performance or savings.')}</p>
  </section>
}
