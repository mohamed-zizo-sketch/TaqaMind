import { ArrowUp, BookOpen, CornerDownLeft, Sparkles, Trash2 } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { Dialog } from '@/components/ui/Dialog';
import { useBakerySession } from '@/features/ml/useBakerySession';
import './factoryGuide.css';

type Props = {ar:boolean; page:string; title:string};
type Reply = {
  memory:{topic:string;facet:string;row:number|null;language:"ar"|"en"};
  raw:string; topic:string; route:string; model:string; guide:string; tip:string;
  facts:string[]; needsSelection:boolean;
};
const normalize=(text:string)=>text.toLowerCase().normalize('NFD').replace(/[\p{M}\p{P}\s]/gu,'');
type Exchange = {question:string; reply:Reply};
const topics:Record<string, [string,string][]> = {
  datasets:[['أختار وحدة الملف ولا وحدة النتيجة؟','Which unit should I select?'],['إمتى البيانات تبقى جاهزة؟','When are my data ready?']],
  ml:[['أنهي دفعة متوقع فيها أعلى فاقد؟','Which batch has the highest estimated loss?'],['يعني إيه MAE؟','What does MAE mean?'],['ليه النموذج ممكن يمتنع عن التوقع؟','Why might a prediction be withheld?']],
  analytics:[['إيه اللي داخل في تكلفة الفاقد؟','What goes into waste cost?'],['هل الوفر ده اتحقق؟','Are these savings realized?']],
  optimization:[['أختار سعة البديل إزاي؟','How do I choose alternative capacity?'],['إزاي أقارن تكلفة الخطتين؟','How do I compare savings?']],
  decisions:[['أراجع إيه قبل ما أصدق الوفر؟','How can I verify potential savings?'],['هل تقدر تنفذ الخطة؟','Can you execute the plan?']],
  reports:[['اشرحلي التقرير ده','Explain this report'],['البديل هيوفر كام؟','How much could the alternative save?'],['فين أكبر فاقد متوقع؟','Where is the largest predicted loss?']],
  jobs:[['المهمة لسه شغالة، أعمل إيه؟','What if a job is still running?']],
  overview:[['أبدأ منين؟','Where should I start?'],['إزاي أتوقع الفاقد لدفعة جديدة؟','How do I forecast a new batch?']],
};
export function FactoryGuide(props:Props) {
  const {activeOrgId,activeFactoryId,session}=useLiveApi();
  const draft=useBakerySession();
  const {model,run}=draft?.selection??{model:'',run:''};
  return <Conversation {...props} key={[activeOrgId,activeFactoryId,session?.user_id,props.page,model,run].join('/')} model={model} run={run}/>;
}
function Conversation({ar,page,title,model,run}:Props & {model:string;run:string}) {
  const {activeOrgId,activeFactoryId,session,handleUnauthorized}=useLiveApi();
  const [open,toggle]=useState(false);
  const [question,type]=useState('');
  const [thread,setThread]=useState<Exchange[]>([]);
  useEffect(()=>{
    const explain=(event:Event)=>{
      toggle(true);
      const key=(event as CustomEvent).detail;
      if(key==='rca')type(ar?'اشرح أسباب زيادة الفاقد والتكلفة وأولويات التحقيق':'Explain excess waste, cost and investigation priorities');
      else if(key==='line')type(ar?'اشرح تنبيهات الخطوط والإجراءات':'Explain line alerts and actions');
      else if(key==='shift')type(ar?'اشرح تنبيهات الورديات والإجراءات':'Explain shift alerts and actions');
      else if(key==='all')type(ar?'اشرح تنبيهات الخطوط والورديات والإجراءات':'Explain line and shift alerts and actions');
      else type(ar?'اشرح مستويات الثقة وانحراف المصنع':'Explain factory confidence and drift')};
    window.addEventListener('ask-factory-monitor',explain);
    return ()=>window.removeEventListener('ask-factory-monitor',explain);
  },[ar]);
  const replyLang=thread.at(-1)?.reply.memory.language??(ar?'ar':'en');
  const suggest=(pair:[string,string])=>pair[replyLang==='ar'?0:1];
  const [pending,setPending]=useState('');
  const [error,fail]=useState('');
  const controller=useRef<AbortController|null>(null);
  const scroll=useRef<HTMLDivElement>(null);
  const field=useRef<HTMLTextAreaElement>(null);
  const t=(a:string,b:string)=>ar?a:b;
  useEffect(()=>()=>controller.current?.abort(),[]);
  useEffect(()=>{
    const log=scroll.current;
    if(!log)return;
    const last=log.querySelector('article:last-of-type');
    if(!pending&&!error&&last) last.scrollIntoView({block:'start'});
    else log.scrollTop=log.scrollHeight;
  },[thread,pending,error,open]);
  useEffect(()=>{
    if(!session)return;
    const remaining=Date.parse(session.expires_at)-Date.now();
    if(!Number.isFinite(remaining)||remaining>2147483647)return;
    const timer=window.setTimeout(()=>{
      controller.current?.abort();
      setThread([]);type('');toggle(false);handleUnauthorized();
    },Math.max(0,remaining));
    return ()=>window.clearTimeout(timer);
  },[session,handleUnauthorized]);
  function clear(){
    controller.current?.abort();controller.current=null;
    setThread([]);fail('');type('');setPending('');
    field.current?.focus();
  }
  async function ask(value:string){
    const q=value.trim();
    if(!q||controller.current||!session)return;
    if(/-----BEGIN |\bBearer\s+|\b(?:token|password|api[_-]?key)\s*[:=]/i.test(q)){
      fail(t('احذف أي كلمة سر أو مفتاح من السؤال.','Remove passwords and keys before sending.'));return;
    }
    const abort=new AbortController();
    controller.current=abort;
    fail('');type('');setPending(q);
    try{
      const response=await fetch('/api/v1/organizations/'+activeOrgId+'/factories/'+activeFactoryId+'/copilot',{
        method:'POST',credentials:'same-origin',cache:'no-store',signal:abort.signal,
        headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf_token},
        body:JSON.stringify({question:q,memory:thread.map(x=>x.reply.memory),page,language:ar?'ar':'en',model:model||null,run:run||null})
      });
      if(abort.signal.aborted)return;
      if([401,403,404,409].includes(response.status)){
        setThread([]);
        if(response.status===401) handleUnauthorized();
        fail(t('راجع تسجيل الدخول والمصنع والتوقع المختار.','Check your sign-in, factory and forecast selection.'));
        return;
      }
      if(response.status===429){
        fail(t('المساعد مشغول. جرّب بعد دقيقة.','Assistant is busy. Try again in a minute.'));
        type(q);return;
      }
      if(!response.ok)throw Error();
      const reply:Reply=await response.json();
      if(!abort.signal.aborted) setThread(old=>[...old.slice(-5),{question:q,reply}]);
    }catch{
      if(!abort.signal.aborted){
        fail(t('تعذّر تشغيل المساعد المحلي. راجع الاتصال وجرّب تاني.','Local assistant unavailable. Check connectivity and try again.'));
        type(q);
      }
    }finally{
      if(controller.current===abort){controller.current=null;setPending('');field.current?.focus()}
    }
  }
  return <>
    <button className="fg-open" data-testid="guide-open" aria-haspopup="dialog" onClick={()=>toggle(true)}>
      <Sparkles size={16} aria-hidden/>{t('اسأل طاقة مايند','Ask TaqaMind')}
    </button>
    <Dialog open={open} onOpenChange={toggle} drawer className="fg-panel" title="TaqaMind Copilot"
      description={t('مساعد محلي · إرشادات وأرقام للقراءة فقط','Local guide · Read only')+'  /  '+title}>
      <div className="fg-body">
        <div className="fg-log" ref={scroll} role="log" aria-label={t('المحادثة','Conversation')} aria-live="polite">
          {thread.length===0&&!pending&&<div className="fg-intro">
            <Sparkles aria-hidden size={25}/>
            <h3>{t('تحب تفهم إيه في الصفحة دي؟','What would you like to understand?')}</h3>
            <p>{run?t('أقدر أشرح آخر نسخة محفوظة للتوقع المختار. أي تعديل لسه ما اتحفظش مش هيظهر هنا.','I can explain the saved version of this forecast. Unsaved edits are excluded.'):t('اسأل عن الخطوات. لعرض أرقام معينة اختار توقع محفوظ من التقارير.','Ask about the steps. Select a saved forecast in Reports for figures.')}</p>
            {(topics[page]??topics.overview??[]).map(pair=><button key={pair[1]} onClick={()=>void ask(t(...pair))}>{t(...pair)}<CornerDownLeft size={16} aria-hidden/></button>)}
          </div>}
          {thread.map(({question:q,reply:r},i)=>{
            const t=(a:string,b:string)=>r.memory.language==='ar'?a:b;
            return <article key={i} lang={r.memory.language} dir={r.memory.language==='ar'?'rtl':'ltr'}>
            <p dir="auto" className="fg-q">{q}</p>
            {r.facts.length>0&&<section className="fg-data"><strong>{r.topic==='monitor'?t('مراقبة المصنع · تجريبي','Factory monitoring · Lab'):r.topic==='metrics'?t('تقييم النموذج المختار','Selected model evaluation'):t('من التوقع المختار · تقديرات','Selected forecast · Estimates')}</strong>
              {r.facts.map(f=><div key={f}>{f}</div>)}</section>}
            <div className="fg-label"><BookOpen size={15} aria-hidden/>{t('دليل المنصة','Platform guide')} · {r.raw==='monitor'?t('حسابات المصنع','Factory calculations'):r.raw==='context'?t('من سياق السؤال','Context'):('Qwen '+r.model)}</div>
            <p>{r.guide}</p>
            {r.tip&&<p className="fg-tip"><strong>{t('معلومة من دليل المخبز','Bakery guide')}</strong><br/>{r.tip}</p>}
            {r.needsSelection&&r.topic==='metrics'&&<Link to="/workspace/ml" onClick={()=>toggle(false)}>{t('اختار نموذج لعرض نتائج التقييم','Select a model for evaluation results')}</Link>}
            {r.needsSelection&&r.topic!=='metrics'&&<Link to="/workspace/reports" onClick={()=>toggle(false)}>{t('اختار توقع من التقارير عشان تشوف الأرقام','Select a forecast in Reports to see figures')}</Link>}
            {!r.needsSelection&&r.route!==page&&r.topic!=='unknown'&&r.topic!=='action'&&
              <Link to={'/workspace/'+r.route} onClick={()=>toggle(false)}>{t('افتح الصفحة المرتبطة','Open related page')}</Link>}
          </article>})}
          {thread.length>0&&!pending&&<div className="fg-next" lang={replyLang} dir={replyLang==="ar"?"rtl":"ltr"}>
            {(topics[thread.at(-1)?.reply.route??page]??topics.overview??[])
              .filter(pair=>!thread.some(x=>normalize(x.question)===normalize(suggest(pair)))).slice(0,2)
              .map(pair=><button key={pair[1]} onClick={()=>void ask(suggest(pair))}>{suggest(pair)}</button>)}
          </div>}
          {pending&&<><p className="fg-q" dir="auto">{pending}</p><p role="status">{t('براجع سؤالك… أول رد ممكن يستغرق شوية.','Checking your question… First reply may take longer.')}</p></>}
          {error&&<p role="alert">{error}</p>}
        </div>
        <form onSubmit={e=>{e.preventDefault();void ask(question)}}>
          <textarea ref={field} dir="auto" aria-label={t('سؤالك','Your question')} value={question} maxLength={400} rows={2}
            placeholder={t('اسأل بالعربي أو بالإنجليزي…','Ask in English or Arabic…')} readOnly={!!pending}
            onChange={e=>type(e.target.value)} onKeyDown={e=>{
              if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();void ask(question)}
            }}/>
          <div><button type="button" onClick={clear}><Trash2 size={15} aria-hidden/>{t('مسح المحادثة','Clear chat')}</button>
            <button type="submit" disabled={!question.trim()||!!pending}>{t('إرسال','Send')}<ArrowUp size={16} aria-hidden/></button></div>
          <small>{t('ما تكتبش أسرار أو بيانات شخصية. بافتكر آخر ٦ مواضيع هنا. تقدر تبدّل بين العربي والإنجليزي.','Do not share secrets or personal data. I remember six topics here. Switch languages any time.')}</small>
        </form>
      </div>
    </Dialog>
  </>;
}


