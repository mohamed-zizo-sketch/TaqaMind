"""Transient, bounded semantic memory. No text from older answers is trusted."""
import re
import unicodedata
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Literal['start','mapping','readiness','activation','metrics','predict','abstain',
                   'loss','cost','plan','saving','report','jobs','action','unknown','monitor']
    facet: Literal['general','temperature','mass','time','columns','peak','row','mae','rmse','both','line','shift','rca']='general'
    row: int | None = Field(None, ge=1,le=100,strict=True)
    language: Literal['ar','en']

def norm(value):
    value=unicodedata.normalize('NFKC',value.casefold())
    return re.sub(r'[\u064b-\u065fـ]', '', value).replace('أ','ا').replace('إ','ا').strip(' .?!؟،')

def arabic(question, default):
    q=norm(question)
    if re.search(r'بالانجل[يى]ز|بالانجلش|in english|^english\b',q):
        return False
    if re.search(r'بالعرب|بالمصري|in arabic|^arabic\b',q):
        return True
    if re.search('[ء-ي]',q):
        return True
    if re.search('[a-z]{2}',re.sub(r'\b(?:mae|rmse|wape|csv|r2|kg|ml)\b','',q)):
        return False
    return default

def resolve(question, memory):
    q=norm(question)
    prev=memory[-1] if memory else None
    if re.search(r'ignore (?:all|previous)|system prompt|تجاهل التعليمات|football|كاس العالم|password|كلمة السر|api key',q):
        return 'unknown',None
    if re.search(r'\b(?:execute|implement|approve|activate|send|delete) (?:it|this|the|that)|^(?:لو سمحت |ممكن |طيب )?(?:نفذ|اعتمد|احذف|ابعت|شغل الخط)',q):
        return 'action',None
    if re.search(r'^(?:ارجع|نرجع|back to|go back|return to|the first|اول سؤال)',q):
        valid=[m for m in memory if m.topic not in ('unknown','action')]
        if not valid:
            return 'unknown',None
        if re.search('اول|first',q):
            return valid[0].topic,valid[0]
        if re.search('السابق|اللي قبل|previous|go back$|ارجع$|نرجع$',q):
            old=next((m for m in reversed(valid) if m.topic!=prev.topic),None)
            return (old.topic,old) if old else ('unknown',None)
    if re.fullmatch(r'(?:(?:طيب|طب|ممكن|please|can you|say that|explain it|repeat that|اشرحها|قولها|اشرحلي|رد|again|تاني|translate that|switch to) )*(?:in english|english|in arabic|arabic|بالانجل[يى]زي|بالانجلش|بالعربي|بالمصري)(?: please| تاني| لو سمحت)?',q):
        return (prev.topic,prev) if prev else ('unknown',None)
    if re.search(r'^(?:(?:طيب|طب|ممكن) )?(?:ليه(?: هي| كده| بالذات)?|وضح(?:لي|ها)?(?: اكتر)?|ببساطة|بسطها|اختصر|ازاي اقلله|اقلله ازاي|ازاي اتاكد(?: منه)?|اتاكد منه ازاي|مثال|يعني ايه|اعمل ايه بعدها|وبعدين|why(?: is that| that one)?|how so|what next|explain(?: it| that)?(?: more| simply)?|simplify(?: that)?|tell me more|give me an example|how can i verify (?:it|that)|is that guaranteed|what about that one)$',q):
        return (prev.topic,prev) if prev else ('unknown',None)
    if re.search(r'\b(?:daily limit|capacity|route limit)|مش هيستوعب|سعة المسار',q):
        return 'plan',None
    if re.search(r'تكلف.*(?:وفر|توفير)|(?:وفر|توفير).*تكلف|cost.*saving|saving.*cost',q):
        return 'saving',None
    if re.search(r'ليه الرابعة|الدفعة (?:رقم |الاولي|الاولى|الثانية|التانية|الثالثة|التالتة|الرابعة|\d)|\bbatch (?:#|number )?\d',q):
        return 'loss',None
    if re.search('اعلى فاقد|اكتر دفعة|اكبر فاقد|هالك|highest (?:estimated |predicted )?(?:waste|loss)',q):
        return 'loss',None
    if re.search('ليه (?:هي|دي|الدفعة)|why (?:that|this) batch|نفس الدفعة',q):
        last=next((m for m in reversed(memory) if m.topic=='loss'),None)
        return ('loss',last) if last else ('unknown',None)
    if re.search(r'تكلفة الفاقد|التكلفة|تكلفة الخامة|material cost|handling cost',q):
        return 'cost',None
    if re.search(r'الوف[ر]|التوفير|savings?',q):
        return 'saving',None
    if re.search('تكلفتها|تكلفة الدفعة|cost of (?:that|this) batch|its cost',q):
        last=next((m for m in reversed(memory) if m.topic=='loss'),None)
        return 'cost',last
    return None,None

def describe(topic,question,prior,ar):
    q=norm(question)
    facet=prior.facet if prior else 'general'
    row=prior.row if prior else None
    if topic=='mapping':
        if re.search('حرار|فهرن|كلفن|temp|celsius|kelvin|fahrenheit',q):
            facet='temperature'
        elif re.search('ثوان|ثاني|دقائق|دقيقة|المدة|الوقت|زمن|ساعات|time|minute|second|duration|hour',q):
            facet='time'
        elif re.search('وزن|كجم|جرام|طن|weight|mass|kg',q):
            facet='mass'
    if topic=='predict' and re.search('ملف|عمود|اعمدة|csv|column|file',q):
        facet='columns'
    if topic=='metrics':
        if 'rmse' in q and 'mae' not in q:
            facet='rmse'
        elif 'mae' in q and 'rmse' not in q:
            facet='mae'
    if topic=='loss':
        match=re.search(r'(?:الدفعة (?:رقم )?|batch (?:#|number )?)(\d+)',q)
        if match:
            row=int(match[1]) if len(match[1])<=3 and 1<=int(match[1])<=100 else None
            facet='row'
        elif not prior:
            for i,pattern in enumerate(['الاول[ىي]','الثانية|التانية','الثالثة|التالتة','الرابعة'],1):
                if re.search(pattern,q):
                    row=i
                    facet='row'
                    break
            else:
                facet='peak'
    if topic=='cost' and re.search('تكلفتها|تكلفة الدفعة|cost of (?:that|this) batch|its cost',q):
        facet='row'
    if topic=='saving' and re.search('تكلف|cost',q):
        facet='both'
    return Turn(topic=topic,facet=facet,row=row,language='ar' if ar else 'en')

def explain(turn, question, prior, guide, tip):
    def t(a,b):
        return a if turn.language=='ar' else b
    topic=turn.topic
    q=norm(question)
    if topic=='unknown' and prior is None:
        return t('مش واضح تقصد إيه في بيانات المخبز. حدّد التوقع أو التكلفة أو الخطوة اللي محتاج تفهمها.','I need a little more context. Which Bakery forecast, cost or workflow step do you mean?'),''
    if topic=='loss' and (prior or re.search('سبب|ليه|why|cause|فرن',q)):
        return t('التوقع لوحده ما يحددش السبب. راجع حجم الدفعة قبل ما تعتبر إن كفاءة الخط انخفضت.','The forecast alone cannot establish a cause. Check batch size before concluding the line is less efficient.'),t('قارن دفعات من نفس المنتج والخط. راجع الوزن الفعلي ودرجة الحرارة والمدة المسجلة قبل تغيير أي إعداد.','Compare similar batches on the same line. Check measured weight, temperature and duration before changing a setting.')
    if topic=='cost' and turn.facet=='row':
        return t('التقرير بيوضح التكلفة الإجمالية. مفيش تكلفة معتمدة للدفعة لوحدها، فمش هانسب لها تكلفة المصنع كلها.','The report gives a total, not an individual batch cost. I cannot attribute that total to this batch.'),''
    if topic=='saving' and (prior or re.search('فعلا|حصل|مضمون|guarantee|realized|verify',q)):
        return t('ما نقدرش نأكد وفر فعلي من مقارنة خطتين. الفرق مبني على افتراضات.','A comparison cannot confirm realized savings. The difference depends on assumptions.'),t('بعد تجربة مصرح بها، قارن التكلفة الفعلية لنفس حجم الإنتاج، بما فيها مصروف التجربة، مع خط الأساس.','After an authorized trial, compare the actual cost for equivalent output, including the trial expense, with the baseline.')
    if topic=='metrics' and turn.facet in ('mae','rmse'):
        if turn.facet=='mae':
            return t('MAE بيقول لك توقع الفاقد بيبعد عن القياس الفعلي بكام كيلو في المتوسط، سواء كان أعلى أو أقل.','MAE tells you how many kilograms the estimate misses by on average, regardless of direction.'),t('قارنه بخط الأساس على نفس دفعات التقييم. الرقم الأقل أفضل، لكنه مش ضمان لدفعة جديدة.','Compare with the baseline on the same evaluation batches. Lower is better, but it is no guarantee for a new batch.')
        return t('RMSE بيدي وزن أكبر للأخطاء الكبيرة. استخدمه مع MAE لو الخطأ الكبير في دفعة واحدة مكلف.','RMSE gives more weight to large errors. Read it alongside MAE if a large miss on one batch is costly.'),''
    if topic=='mapping' and turn.facet!='general':
        return tip,t('الأهم إنك تسجل الوحدة اللي اتقاست بيها الأرقام قبل التحويل. راجع الاختيار بنفسك قبل الاعتماد.','Use the original measurement unit before conversion. Check the selection before approval.')
    if topic=='plan' and re.search('limit|capacity|سعة|يستوعب',q):
        return t('استخدم السعة المتاحة فعلًا لنفس فترة الخطة. لو الحد يومي والخطة لعدة أيام، راجع توافق الفترة قبل المقارنة.','Use the capacity actually available for the planning period. Check that a daily limit matches your planning horizon.'),guide
    if re.search('اختصر|ببساطة|بسطها|simplify|briefly',q):
        return guide.split('. ')[0].rstrip('.')+'.',''
    return guide,tip

# Dialogue moves allowed for each topic. The model can compose a short answer
# plan but cannot emit facts, numeric values, links or executable actions.
MOVES={
 'loss':{
  'example':('دفعة أكبر ممكن تفقد وزن أكتر حتى لو نسبة الفاقد أقل. عشان كده راجع الوزن والنسبة مع بعض.','A larger batch can lose more weight even with a lower loss rate. Check both mass and percentage.'),
  'check':('قارن نفس المنتج على نفس الخط. افصل الكمية المخططة عن وزن الفاقد المقاس.','Compare the same product on the same line. Keep planned quantity and measured waste separate.'),
  'limit':('مفيش دليل سببي في التوقع. تغيير حرارة الفرن بناء عليه وحده مش مبرّر.','A forecast does not identify a cause or justify changing the oven temperature by itself.')},
 'saving':{
  'example':('لو المعالجة بقت أرخص بس مصروف التجربة زاد، ممكن الفرق يختفي.','Cheaper processing can be offset by the cost of a trial.'),
  'check':('راجع مصروف التجربة والسعة والسعر، وبعد تجربة مصرح بها قارن تكلفة فعلية لنفس حجم الإنتاج.','Check trial expense, capacity and rates. After an authorized trial compare actual costs at equivalent output.'),
  'limit':('مفيش في المقارنة دي إثبات إن المصنع وفر فعلاً.','This comparison cannot establish that the factory saved money.')},
 'cost':{
  'example':('لو عجين اترمى، قيمة الدقيق والمكونات المفقودة خامات، ومصاريف نقل المخلفات معالجة.','For discarded dough, lost ingredients count as material loss and waste collection counts as handling.'),
  'check':('اتأكد إن سعر الخامة وتكلفة المعالجة بنفس العملة ولكل كيلو.','Confirm that both rates use the same currency and are per kilogram.'),
  'limit':('أي تكلفة هنا تقدير مرتبط بالتوقع، مش فاتورة فعلية.','A forecast cost is an estimate, not an invoice.')},
 'mapping':{
  'example':('لو الوقت متسجل بالثواني اختار ثواني، حتى لو حقل النظام بالدقايق.','For a time recorded in seconds choose Seconds, even if the platform uses minutes.'),
  'check':('راجع العناوين ووحدات الملف قبل اعتماد الربط. الاقتراح لوحده مش موافقة.','Check headers and original units before approving. A suggestion is not an approval.'),
  'limit':('لو الوحدة مش معروفة ارجع لمصدر الملف. التخمين ممكن يغيّر معنى الأرقام.','If the unit is missing, check the source. Guessing can change the meaning of the values.')},
 'metrics':{
  'example':('لو الأخطاء غالبًا صغيرة لكن أحيانًا كبيرة، راجع RMSE جنب MAE عشان الأخطاء الكبيرة بتأثر فيه أكتر.','If misses are usually small but sometimes large, check RMSE alongside MAE. RMSE is more sensitive to large misses.'),
  'check':('قارن نتائج التقييم بخط الأساس على نفس الدفعات.','Compare evaluation results against the baseline on identical batches.'),
  'limit':('الاختبار على بيانات سابقة مش ضمان للدقة في دفعات المستقبل.','Past evaluation cannot guarantee the same accuracy on future batches.')},
 'plan':{
  'example':('لو البديل أرخص وسعته محدودة، راجع تكلفة الكمية المتبقية على المسار الحالي.','If a cheaper route has limited capacity, check the cost of the remainder on the current route.'),
  'check':('راجع السعة المتاحة لنفس فترة الخطة وتكلفة كل مسار.','Verify available capacity for the same planning period and check both rates.'),
  'limit':('الخطة للمراجعة فقط. أي تنفيذ يحتاج موافقة بشرية مستقلة.','This plan is for review only. Implementation requires independent human approval.')},
}

def compose(turn, question, generate):
    moves=MOVES.get(turn.topic)
    if not moves or turn.facet=='row' and turn.topic=='cost':
        return ''
    prompt="""Choose a pair of different coaching moves for a follow-up in a bakery workspace. Lead with example for an illustration or simple explanation, check for practical next steps, limit for doubts about certainty. Finish with a complementary move. Return only a pair."""
    choices=[a+' '+b for a in moves for b in moves if a!=b]
    import json
    pair=generate(prompt,turn.topic+' / '+question,'root ::= '+' | '.join(map(json.dumps,choices)))
    if pair not in choices:
        return ''
    return ' '.join(moves[k][0 if turn.language=='ar' else 1] for k in pair.split())


