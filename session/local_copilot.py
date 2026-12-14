"""Mounted by the isolated HTTPS launcher only."""
from collections import deque
import hmac
import re
from dialogue import Turn,arabic
from time import monotonic
from math import fsum
from taqamind.backend.postgres_authority import PostgresAuthority, translate_errors
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from taqamind.backend.api import SCOPE, mutation_access, service
from taqamind.backend.services import Access, Call, Operation
from local_brain import Busy, LocalModel


class Question(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)
    question: str = Field(min_length=1,max_length=400)
    previous: str = Field(default='',max_length=400)
    memory: tuple[Turn,...] = Field(default=(),max_length=6)
    page: Literal['overview','ml','datasets','jobs','reports','analytics','optimization','decisions','settings','factories']
    language: Literal['ar','en']
    model: UUID | None = None
    run: UUID | None = None


@translate_errors
def check_scope(authority,call):
    if not isinstance(authority,PostgresAuthority):
        raise HTTPException(503)
    credential=authority._token(call)
    if not call.access.csrf_token or not hmac.compare_digest(authority.csrf_for(credential),call.access.csrf_token):
        raise HTTPException(403)
    with authority._scoped(call,credential) as scope:
        for capability in ('ml:read','dataset:read','artifact:read'):
            scope.require_factory(call,capability)


def evidence(view, ar, topic):
    def t(a,b):
        return a if ar else b
    if topic=='metrics':
        lines=[]
        for metric in ('mae','rmse'):
            selected=view.metrics.get(metric)
            base=view.baseline.get(metric)
            if selected is not None:
                label=metric.upper()
                lines.append(t(f'{label} للنموذج {selected:.3f} كجم.',f'Model {label} {selected:.3f} kg.'))
                if base is not None:
                    lines.append(t(f'{label} لخط الأساس {base:.3f} كجم.',f'Baseline {label} {base:.3f} kg.'))
        return lines or [t('مقاييس التقييم غير متاحة.','No evaluation available.')]
    if not view.prediction:
        return [t('لا يوجد توقع متاح لهذا الاختيار.','No forecast available for this selection.')]
    rows=[r for r in view.rows if r.estimate is not None]
    result=[t(f'صدرت تقديرات لـ {len(rows)} من {len(view.rows)} دفعات.',
              f'{len(rows)} of {len(view.rows)} batches have estimates.')]
    if rows:
        if len(rows)==len(view.rows):
            total=fsum(r.estimate for r in rows)
            result.append(t(f'إجمالي الفاقد المتوقع {total:.3f} كجم.',f'Total predicted waste {total:.3f} kg.'))
        peak=max(rows,key=lambda r:r.estimate)
        result.append(t(f'أعلى فاقد متوقع بالوزن في الدفعة ⁨{peak.label}⁩ بمقدار {peak.estimate:.3f} كجم.',
                        f'Highest predicted loss by mass is ⁨{peak.label}⁩ at {peak.estimate:.3f} kg.'))
    if len(rows)!=len(view.rows):
        result.append(t('القيم غير المتاحة لا تُحسب كصفر.','Missing estimates are not zero.'))
    if topic in ('abstain','loss'):
        return result
    if topic!='report':
        result=[]
    saved=view.saved if view.can_plan else None
    if saved and saved.cost.prediction==view.prediction:
        result.append(t(f'تقدير التكلفة المحفوظ رقم {saved.revision} يساوي {saved.cost.total} جنيه.',
                        f'Saved estimate v{saved.revision} totals EGP {saved.cost.total}.'))
        if topic=='cost':
            result.append(t(f'خامات {saved.cost.material} جنيه ومعالجة {saved.cost.handling} جنيه.',
                            f'Materials EGP {saved.cost.material} and handling EGP {saved.cost.handling}.'))
            return result
        plan=saved.decision
        if plan and plan.prediction==view.prediction:
            result.append(t(f'تكلفة البديل {plan.proposed} جنيه.',f'Alternative cost EGP {plan.proposed}.'))
            if saved.options and topic in ('plan','saving'):
                result.append(t(f'الافتراضات تشمل فاقدًا متبقيًا {saved.options.residual} كجم ومصروف تجربة {saved.options.expense} جنيه.',
                                f'Assumed residual waste {saved.options.residual} kg and trial expense EGP {saved.options.expense}.'))
                result.append(t(f'توزيع مقترح للمعالجة فقط، {plan.alternative_kg} كجم للمسار البديل و{plan.normal_kg} كجم للمسار الحالي.',
                                f'Proposed handling only, {plan.alternative_kg} kg via alternative and {plan.normal_kg} kg via current route.'))
            if plan.saving<0:
                result.append(t(f'تكلفة إضافية محتملة {abs(plan.saving)} جنيه.',f'Potential extra cost EGP {abs(plan.saving)}.'))
            else:
                result.append(t(f'وفر محتمل {plan.saving} جنيه. لا توجد هنا قياسات تثبت تحققه.',
                                f'Potential savings EGP {plan.saving}. No measured savings established here.'))
        else:
            result.append(t('لا توجد مقارنة محفوظة هنا.','No saved comparison here.'))
    elif view.can_plan:
        result.append(t('لا توجد تكلفة محفوظة لهذا التوقع.','No saved cost for this forecast.'))
    else:
        result.append(t('تفاصيل التخطيط غير متاحة لهذا الحساب.','Planning details unavailable for this account.'))
    return result


def install(app,settings):
    models={size:LocalModel(size=='8B') for size in ('4B','8B')}
    from threading import Lock
    gate=Lock()

    def run(data,ar):
        if not gate.acquire(blocking=False):
            raise Busy()
        try:
            size=settings.read_text(encoding='ascii').strip()
            for name,m in models.items():
                if name!=size:
                    m.close()
            if size not in models:
                raise Busy()
            return models[size].answer(data.question,data.previous,data.page,ar,data.memory)
        finally:
            gate.release()
    hits=deque(maxlen=20)

    @app.post('/api/v1'+SCOPE+'/copilot',include_in_schema=False)
    async def copilot(request:Request,organization_id:UUID,factory_id:UUID,
                      data:Question,access:Annotated[Access,Depends(mutation_access)]):
        svc=service(request)
        csrf=request.headers.getlist('x-csrf-token')
        if len(csrf)!=1 or not csrf[0].isascii():
            raise HTTPException(403)
        if data.run and not data.model:
            raise HTTPException(422)
        scope=Call(Operation.WORKSPACE,access,organization_id,factory_id,data.model,report_id=data.run)
        # Check scope before spending compute. Never pass the overview to the model.
        await run_in_threadpool(check_scope,svc.authority,scope)
        now=monotonic()
        if len(hits)==hits.maxlen and now-hits[0]<60:
            raise HTTPException(429)
        hits.append(now)
        if any(re.search(r'-----BEGIN |\bBearer\s+|\b(?:token|password|api[_-]?key)\s*[:=]',text,re.I) for text in (data.question,data.previous)):
            raise HTTPException(422)
        ar=arabic(data.question,(data.memory[-1].language if data.memory else data.language)=='ar')
        from monitor_answers import matches, explain
        from investigation_answers import requested,answer
        if requested(data.question) or matches(data):
            report=await svc.execute(Call(Operation.MONITOR,access,organization_id,factory_id))
            question=data.question
            if data.memory and data.memory[-1].topic=="monitor" and not matches(data.model_copy(update={"memory":()})):
                question=data.memory[-1].facet
            if requested(question):return answer(report,ar)
            return explain(report,ar,question)
        data=data.model_copy(update={"memory":tuple(m for m in data.memory if m.topic!="monitor")})
        try:
            reply=await run_in_threadpool(run,data,ar)
        except Busy:
            raise HTTPException(429) from None
        except Exception:
            raise HTTPException(503) from None
        # No connections retained during model execution. Recheck revocation and selection.
        context=reply['topic'] in {'loss','cost','plan','report','saving','abstain'}
        metric=reply['topic']=='metrics'
        reply['needsSelection']=bool((context and not data.run) or (metric and not data.model))
        reply['facts']=[]
        facet=reply['memory']['facet']
        if reply['topic']=='cost' and facet=='row':
            reply['needsSelection']=False
            context=False
        if not (context or metric) or reply['needsSelection']:
            await run_in_threadpool(check_scope,svc.authority,scope)
            return reply
        view=await svc.execute(scope)
        if (data.model and data.model!=view.selected) or (data.run and data.run!=view.prediction):
            raise HTTPException(409)
        if reply['topic']=='loss' and facet=='row':
            n=reply['memory']['row']
            if not n or n>len(view.rows):
                reply['facts']=['رقم الصف مش موجود في التوقع المختار.' if ar else 'No such row in the selected forecast.']
                reply['guide']='راجع ترتيب الصفوف في ملف التوقع.' if ar else 'Check the prediction file row order.'
                reply['tip']=''
            else:
                row=view.rows[n-1]
                value=row.estimate
                label=f'⁨{row.label}⁩'
                if value is None:
                    line=f'صف البيانات {n} · {label} · التوقع غير متاح، مش صفر.' if ar else f'Data row {n} · {label} · Estimate unavailable, not zero.'
                else:
                    line=f'صف البيانات {n} · {label} · الفاقد المتوقع {value:.3f} كجم.' if ar else f'Data row {n} · {label} · Predicted waste {value:.3f} kg.'
                reply['facts']=[line]
        else:
            reply['facts']=evidence(view,ar,reply['topic'])
        return reply

