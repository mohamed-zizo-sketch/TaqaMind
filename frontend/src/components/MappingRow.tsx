import type {LiveDataset} from '@/api/client';
import { units, acceptsUnit, missingFields } from '@/api/csv';
const names: Record<string,[string,string]> = {
 factory_id:['Factory ID','معرّف المصنع'],batch_id:['Batch ID','رقم الدفعة'],
 production_timestamp:['Production date and time','تاريخ ووقت الإنتاج'],production_line_id:['Production line','خط الإنتاج'],
 product_category:['Product category','فئة المنتج'],planned_batch_quantity_kg:['Planned batch weight','وزن الدفعة المخطط'],
 planned_raw_material_kg:['Planned raw material weight','وزن الخامات المخطط'],planned_processing_temp_c:['Planned oven temperature','درجة حرارة الفرن المخططة'],
 planned_processing_duration_min:['Planned baking time','مدة الخَبز المخططة'],planned_shift:['Planned shift','الوردية المخططة'],
 waste_quantity_kg:['Measured batch waste','وزن الفاقد المقاس لكل دفعة'],actual_yield_pct:['Actual production yield','نسبة العائد الفعلي']
};
const title=(k:string,ar:boolean)=>names[k]?.[ar?1:0]??k;
export function MappingSummary({ar,columns,mapped,required,options,chosen,prediction=false}:{
 ar:boolean;columns:string[];mapped:string[];required:string[];options:Record<string,string|null>;chosen:Record<string,string>;prediction?:boolean
}){
 const missing=missingFields(required,mapped);
 const issues=columns.filter((c,i)=>{
  const k=mapped[i]!;
  return !Object.hasOwn(options,k)||mapped.indexOf(k)!==mapped.lastIndexOf(k)
    ||(prediction&&['waste_quantity_kg','actual_yield_pct'].includes(k))||!acceptsUnit(options[k],chosen[c]);
 });
 return <div role="status" data-testid="mapping-progress" className="text-sm font-medium">
  {ar?'أعمدة جاهزة للمراجعة':'Columns ready for review'} · <bdi>{columns.length-issues.length} / {columns.length}</bdi>
  {issues.length>0&&<p>{ar?'راجع الحقول أو الوحدات في':'Check fields or units for'} {issues.map(c=><bdi className="mx-1 underline" key={c}>{c}</bdi>)}</p>}
  {missing.length>0&&<p data-testid="missing-required" role="alert">{ar?'الحقول المطلوبة غير المربوطة':'Required fields still missing'} · {missing.map(k=>title(k,ar)).join(ar?'، ':', ')}. {ar?'اربط كل حقل بعمود موجود. لو البيانات ناقصة، أضفها في الملف وارفعه من جديد.':'Map each field to a column. If the data is missing, add it to your CSV and upload again.'}</p>}
  {!issues.length&&!missing.length&&<p>{ar?'راجع الربط والوحدات ثم اضغط اعتماد. لا يتم الاعتماد تلقائيًا.':'Review these matches and units before approving. Approval is manual.'}</p>}
 </div>
}
export function UnitHelp({ar}: {ar:boolean}) {
  return <div className="space-y-1 rounded-lg border p-3 text-sm" style={{background:'var(--surface-subtle)',borderColor:'var(--border)'}}>
    <strong>{ar ? 'اختَر وحدة الأرقام في ملفك قبل التحويل' : 'Choose the unit used in your CSV'}</strong>
    <p>{ar ? 'النظام يحوّل القيم للوحدة المطلوبة عند المعالجة. مثلًا لو المدة في الملف ١٨٠٠ ثانية، اختر الثواني لتحويلها إلى ٣٠ دقيقة. راجع كل الاقتراحات قبل الاعتماد.' : 'The system converts values during processing. If your file contains 1,800 seconds, select Seconds. The system uses 30 minutes. Review each suggestion before approval.'}</p>
    <p className="text-xs">{ar ? 'الوحدة المقترحة مأخوذة من اسم العمود فقط. لو مفيش وحدة في الاسم، راجع وحدة الملف السابق أو اختَر وحدة الأرقام بنفسك.' : 'Only explicit header units are prefilled. Check any previous unit against this file before using it.'}</p>
  </div>
}

type RowProps = {
  candidate:NonNullable<LiveDataset['review_candidates']>[string]|undefined;
  memory:string|undefined; previous:string|undefined;
  ar:boolean; prediction?:boolean; unitHint:string|undefined; column:string; field:string; suggested:boolean;
  options:Record<string,string|null>; duplicate:boolean; value:string;
  disabled:boolean; onField:(field:string,unit?:string)=>void; onUnit:(unit:string)=>void;
};

export function MappingRow({ar,prediction,candidate,memory,previous,unitHint,column,field,suggested,options,duplicate,value,disabled,onField,onUnit}: RowProps) {
  const allowed = Object.keys(options).filter(k=>!prediction || (k!=='waste_quantity_kg' && k!=='actual_yield_pct'));
  const valid = allowed.includes(field);
  const target = valid ? options[field] : null;
  const choices = target ? units[target] : undefined;
  const remembered=memory==='remembered'&&(suggested||column===field);
  const previousChoice=remembered&&choices?.find(([code])=>code===previous);
  const offer = !valid&&candidate&&!memory&&allowed.includes(candidate.field)
    &&(!candidate.unit||acceptsUnit(options[candidate.field],candidate.unit)) ? candidate : null;
  const warning = offer?'':!valid ? (ar?'حدد الحقل المقابل':'Select a field')
    : duplicate ? (ar?'تم اختيار الحقل لعمود آخر':'Field already used by another column')
    : target && !choices ? (ar?'الوحدة غير مدعومة هنا':'Unsupported unit in this profile')
    : target && !acceptsUnit(target,value) ? (ar?'اختر وحدة الملف':'Choose the file unit') : '';
  const style = {backgroundColor:'var(--surface)',color:'var(--text-primary)',borderColor:'var(--border)'};
  return <div className="grid grid-cols-1 gap-2 border-b py-2 sm:grid-cols-3 sm:items-center" style={{borderColor:'var(--border)'}}>
    <div className="min-w-0"><bdi className="break-all font-medium">{column}</bdi>
      {offer&&<div className="mt-2 space-y-1" data-testid="column-candidate">
        <p className="text-sm">{offer.reason==='spelling'
          ? (ar?'الاسم قريب في الكتابة. هل تقصد':'Possible spelling match. Did you mean')
          : (ar?'صياغة مشابهة. هل تقصد':'Similar wording. Did you mean')} <strong>{title(offer.field,ar)}</strong>{ar?'؟':'?'}</p>
        {offer.unit&&<small className="block">{ar?'الوحدة المكتوبة في العنوان':'Unit in header'} · <bdi>{offer.unit}</bdi></small>}
        <button type="button" className="rounded-md border px-3 py-1.5 font-semibold hover:underline" disabled={disabled}
          data-testid="apply-column-candidate" onClick={()=>onField(offer.field,offer.unit??'')}>
          {ar?'استخدام الاقتراح':'Use suggestion'}
        </button>
      </div>}
      {remembered&&<p data-testid="factory-hint" className="text-sm font-medium" style={{color:'var(--text-primary)'}}>
        {ar?'اقتراح من اعتماد سابق في هذا المصنع. راجعه قبل الاعتماد.':'From a previous approval at this factory. Review before approving.'}
      </p>}
      {memory==='conflict'&&<p data-testid="field-conflict">{ar?'الربط السابق مختلف أو الحقل مستخدم. راجع الاختيار يدويًا.':'Conflicting mapping or field already in use. Review manually.'}</p>}
      {memory==='unit_conflict'&&<p data-testid="unit-conflict">{ar?'الوحدات غير متطابقة. تحقّق من أرقام الملف الحالي.':'Units differ. Check the values in this file.'}</p>}
      {previousChoice&&!value&&<button type="button" className="my-1 underline" data-testid="use-previous-unit" disabled={disabled} onClick={()=>onUnit(previousChoice[0])}>
        {ar?'استخدام وحدة الملف السابق':'Use previous file unit'} · {previousChoice[ar?2:1]} <bdi>({previousChoice[0]})</bdi>
      </button>}
      {suggested && !remembered && <div className="text-xs" style={{color:'var(--text-secondary)'}}>{ar?'اقتراح للمراجعة':'Suggested match'}</div>}
      {warning && <div role="status" style={{color:'var(--status-warning)'}}>⚠ {warning}</div>}
    </div>
    <label className="min-w-0 space-y-1"><span>{ar?'الحقل في النظام':'System field'}</span>
      <select dir={ar?"rtl":"ltr"} className="w-full rounded border p-2" style={style} disabled={disabled}
        aria-label={(prediction?'Prediction mapping for ':'Mapping for ')+column} value={valid?field:''} onChange={e=>onField(e.target.value)}>
        <option value="" disabled>{ar?'اختر الحقل':'Select field'}</option>
        {allowed.map(k=><option value={k} key={k}>{title(k,ar)}</option>)}
      </select>
    </label>
    {target && choices ? <label className="min-w-0 space-y-1">
      <span>{ar?'وحدة الملف':'File unit'} · {ar?'وحدة النظام':'System unit'} <bdi className="font-semibold">{target==='degC'?'°C':target}</bdi></span>
      <select className="w-full rounded border p-2" style={style} disabled={disabled}
        aria-label={(prediction?'Prediction unit for ':'Unit for ')+column} value={value} onChange={e=>onUnit(e.target.value)}>
        <option value="" disabled>{ar?'اختر وحدة الملف':'Select file unit'}</option>
        {choices.map(([code,en,arabic])=><option key={code} value={code}>{ar?arabic:en} ({code})</option>)}
      </select>
      {unitHint&&value===unitHint&&<small className="block">{ar?'مقترحة من اسم العمود':'Suggested from header'}</small>}
    </label> : valid && !target ? <span style={{color:'var(--text-secondary)'}}>{ar?'لا يحتاج وحدة':'No unit needed'}</span> : null}
  </div>
}
