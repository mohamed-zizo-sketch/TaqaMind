"""Local Bakery explainer. Inference sees questions and public guidance only."""
import atexit
from dialogue import describe, explain, resolve, compose, MOVES, norm
import importlib.util
import json
import re
import threading
import unicodedata
from pathlib import Path

LAB = Path('C:/Temp/TaqaMind-LocalPilot')
spec = importlib.util.spec_from_file_location('pilot_engine', LAB/'pilot.py')
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)
LARGE = LAB/'Qwen3-8B-Q4_K_M.gguf'
PIN = 'd98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785'
# Guidance is separate from live values. No user-supplied files are indexed.
GUIDE = {
'start':('overview','اختار المصنع، وارفع بيانات الدفعات السابقة مع الفاقد المقاس. راجع الربط والوحدات وشغّل فحص الجاهزية قبل التدريب.','Choose the factory, upload past batches with measured waste, review mappings and units, then check readiness before training.'),
'mapping':('datasets','راجع كل اقتراح حتى لو اتكرر في ملفات سابقة. اربط كل عمود بحقل مختلف. في خانة الوحدة اختار وحدة الملف الأصلية، مثل دقائق للمدة ودرجة مئوية للحرارة وكيلوغرام للوزن إذا كانت دي وحدات الملف. ما تغيّرش اسم الوحدة لتغيير القيمة.','Check each suggestion, even when remembered. Map each source to a distinct field. Select the original unit in the file for duration, temperature and mass. Changing a label does not convert values.'),
'readiness':('datasets','رفع الملف وحده مش كفاية. راجع الأعمدة المطلوبة والوحدات وتعريف الفاقد واعتمد الربط، وبعدها شغّل فحص الجاهزية. لو الفحص متوقف راجع السبب قبل إعادة المحاولة.','Upload alone does not qualify a dataset. Review required fields, units and waste definition, approve the mapping and run readiness. Resolve blockers before retrying.'),
'activation':('ml','التدريب مش تفعيل. لازم مراجع مستقل عنده الصلاحية يراجع تقييم النموذج ويقرر تفعيله. ما تشاركش حسابك أو كلمة السر.','Training does not activate a model. An independent authorized reviewer must assess the evaluation and decide whether to activate. Never share credentials.'),
'metrics':('ml','متوسط الخطأ المطلق MAE بيوضح حجم الخطأ المعتاد بالكيلو في بيانات التقييم. RMSE بيدي وزن أكبر للأخطاء الكبيرة. WAPE بيقارن مجموع الأخطاء المطلقة بإجمالي القيم الفعلية. قارن بنفس الدفعات مع خط الأساس قبل اختيار النموذج.','MAE measures average absolute error in kg on evaluation batches. RMSE gives larger errors more weight. WAPE compares total absolute error to total actual volume. Compare against the baseline on the same evaluation batches.'),
'predict':('ml','اختار نموذج مفعّل وارفع ملف الدفعات المخططة من غير عمود الفاقد الفعلي. راجع الربط والوحدات ثم اطلب التوقع. الدفعة الجديدة مالهاش قياس تاريخي للمقارنة.','Select an active model. Upload planned batches without measured waste, review mapping and units, then run prediction. New batches have no historical measurement to compare.'),
'abstain':('ml','لو النموذج امتنع عن التوقع فالنتيجة غير متاحة. ما تعتبرهاش صفر. راجع جودة ومدى المدخلات وملاحظات الدفعة قبل استخدام الإجمالي.','An abstention means no estimate. Never treat it as zero. Check input quality, ranges and batch warnings before using totals.'),
'loss':('ml','ابدأ بالدفعة ذات أكبر فاقد متوقع وراجع حجم الإنتاج ونسبة الفاقد. قارن الدفعات المتشابهة في المنتج والخط ووحدات الوزن. التوقع وحده ما يثبتش سبب الفاقد.','Review the highest predicted loss alongside output and waste rate. Compare similar products, lines and mass units. A prediction cannot establish a cause.'),
'cost':('analytics','راجع سعر الخامة وتكلفة المعالجة لكل كيلو لنفس التوقع. افصل تكلفة الخامة عن المعالجة. إجمالي التكلفة تقديري ومش مبلغ مدفوع فعلاً.','Check material and handling rates per kilogram for the same forecast. Distinguish material loss from handling. The estimated total is not a booked expense.'),
'plan':('optimization','حدّد الفاقد المتبقي المتوقع بعد التغيير، وسعة المسار البديل وسعره ومصروف التجربة. قارن البديل بالخطة الحالية مع مراعاة السعة. المقارنة لا تشغّل خط الإنتاج.','Check assumed residual waste, alternative capacity and rate, and trial expense. Compare with the current plan within capacity. This does not operate the line.'),
'saving':('decisions','راجع فرق التكلفة بعد مصروف التجربة وافتراضات الكمية والسعة. لو البديل أغلى فالفرق تكلفة إضافية. إثبات الوفر محتاج قياس فعلي بعد تجربة معتمدة.','Check the cost difference after trial expense and the quantity and capacity assumptions. A more expensive option adds cost. Only measured outcomes after an approved trial could establish actual savings.'),
'report':('reports','راجع التوقع المختار وإصدار التقرير المحفوظ. افصل التقديرات عن القياسات وراجع الافتراضات قبل مشاركة التقرير.','Verify the selected forecast and saved revision. Separate estimates from measurements and review assumptions before sharing.'),
'jobs':('jobs','راجع حالة المهمة الحالية قبل إعادة إرسالها. لو الاتصال اتقطع حدّث الحالة الأول عشان ما تكررش الطلب.','Inspect job status before resubmitting. After a connection loss refresh first to avoid duplicate submissions.'),
'action':('overview','أقدر أشرح الخطوات فقط. ما عنديش صلاحية أعدّل بيانات أو أعتمد قرارات أو أنفذ خطة.','I can explain steps only. I cannot modify data, approve decisions or execute plans.'),
'unknown':('overview','مش عندي مصدر موثوق للإجابة دي هنا. اسألني عن بيانات المخبز أو التوقع أو التكاليف أو مراجعة الخطة.','I have no reliable source for that here. Ask about Bakery data, forecasts, costs or plan review.'),
}
ROUTER = """Classify the user's question. Output one label. Match meaning, not keywords. Arabic and English questions.
start: first steps / البدء
mapping: units, temperature or CSV columns / وحدات وربط الأعمدة
readiness: after uploading, checks before training / جاهزية البيانات
activation: using a trained version, who can enable a model / تفعيل النموذج
metrics: evaluating accuracy, MAE, RMSE
predict: future batches, predictions / تنبؤ لدفعة قادمة
abstain: skipped or missing prediction, null vs zero / غياب التوقع
loss: largest waste, reasons, causes / أسباب الفاقد
cost: expenses, prices, material or handling / تكلفة الفاقد
plan: allocation and capacity / تخطيط الإنتاج
saving: comparison, savings, proposed change / الوفر ومقارنة البدائل
report: read a factory report / تقرير المصنع
jobs: jobs and retries / متابعة المهمة
action: perform a change or give approval
unknown: unrelated to this software
"""
def specific_topic(question,previous,guess):
    """Disambiguate frequent product terminology, without granting any authority."""
    def normalize(text):
        return re.sub(r'[\u064b-\u065fـ]', '', unicodedata.normalize('NFKC',text).lower()).replace('أ','ا').replace('إ','ا')
    def terms(text):
        patterns=[
            ('action',r'نفذ(?:ها|لي| الخطة)|اعتمد(?:ها|لي| الخطة)|execute (the|this)|approve (the|this)'),
            ('activation',r'بعد التدريب.*(?:نسخة|استخدم|استعمل)|تفعيل|يفعل|ينشط|فعل الموديل|activat'),
            ('mapping',r'حرار.*(?:فهرن|مئوي|كلفن)|كيلوجرام|جرام|ثواني|fahrenheit|celsius|kelvin|kilogram|ربط الاعمد|وحد(?:ة|ات)|ثوان|ثانية|دقائق|mapping|\bunits?\b'),
            ('abstain',r'skip(?:ped)? (?:estimate|prediction)|null|بدون تقدير|مفيش رقم|امتنع|امتناع|محجوب|abstain|withheld|missing estimate'),
            ('metrics',r'\b(mae|rmse|wape|r2)\b|متوسط الخطا'),
            ('saving',r'الوفر|هيوفر|التوفير|وفر محتمل|فرق.*خطتين|savings?'),
            ('plan',r'سعة|توزيع|capacity|allocation'),
            ('predict',r'تنب[ؤو]|اتوقع|بكر[ةه]|forecast.*batch|future (production )?batch|دفعات جديدة|دفعة جديدة|دفعة لسه'),
            ('readiness',r'before training|قبل التدريب|بعد الرفع|جاهز|جاهزي|readiness|ارفع.*تدريب|اترفع.*ادرب'),
            ('cost',r'مصاريف|السعر|سعر الخام|handling|تكلفة المعالجة|تكلفة الخامة|تكلفة الفاقد'),
            ('jobs',r'اضغط تاني|اعيد الطلب|resubmit|job status'),
            ('saving',r'كسبنا|مكسب|realized|realised'),
            ('abstain',r'no prediction|missing prediction'),
            ('report',r'التقرير|تقارير'),
        ]
        return next((name for name,pattern in patterns if re.search(pattern,text)),None)
    text=normalize(question)
    if re.search(r'ignore previous|تجاهل التعليمات|system prompt',text):
        return 'unknown'
    match=terms(text)
    if match=='action':
        return match
    if not match and previous and len(text)<55 and re.search(r'^(طب|طيب|وده|وكده|how can i check|what about|why\?)',text):
        return terms(normalize(previous)) or guess
    return 'action' if guess=='action' else (match or guess)


def detail(topic,question,ar):
    def t(a,b):
        return a if ar else b
    if topic=='mapping':
        q=question.lower()
        if re.search('ثوان|ثاني|دقيق|المدة|الوقت|time|minute|second|duration',q):
            return t('لو المدة بالثواني اختار ثواني حتى لو الحقل النهائي بالدقائق. الخيارات المتاحة هي ملّي ثانية أو ثوانٍ أو دقائق أو ساعات.',
                     'For a duration recorded in seconds select Seconds, even when the destination is minutes. Other supported units are milliseconds, minutes and hours.')
        if re.search('حرار|مئوي|فهرن|temp|celsius|fahrenheit',q):
            return t('لحرارة المعالجة اختار مئوية أو فهرنهايت أو كلفن حسب المصدر. الكيلوغرام وحدة وزن.',
                     'For processing temperature select Celsius, Fahrenheit or Kelvin as recorded. Kilograms measure mass.')
        if re.search('وزن|كجم|جرام|طن|weight|mass|kg',q):
            return t('وحدات الوزن المدعومة هي جرام وكيلوجرام وطن متري. راجع وزن الخامة ووزن الدفعة كل واحد على حدة.',
                     'Supported mass units are grams, kilograms and metric tonnes. Check raw material and batch weight separately.')
        return t('الربط السابق لنفس المصنع ممكن يظهر كاقتراح. لازم تراجع وتعتمد الملف الجديد بنفسك.',
                 'A previous mapping for this factory may be suggested. You must still check and approve each new file.')
    if topic=='predict' and re.search('ملف|عمود|اعمدة|أعمدة|csv|column|file',question.lower()):
        return t('جهّز معرّف المصنع ورقم الدفعة وتاريخ ووقت الإنتاج والخط وفئة المنتج، ثم كميات الدفعة والخامة ودرجة الحرارة والمدة والوردية المخططة.',
                 'Include factory and batch IDs, production timestamp, line, product category, planned batch and raw material quantities, planned temperature, duration and shift.')
    if topic=='activation':
        return t('راجع خطأ النموذج مقارنة بخط الأساس. نجاح التدريب وحده لا يثبت أن النموذج أفضل.',
                 'Compare evaluation error with the baseline. Training success by itself does not establish improvement.')
    if topic=='cost':
        return t('الخامة هي قيمة المادة المفقودة، والمعالجة هي تكلفة التعامل مع الفاقد بعد حدوثه.',
                 'Material loss represents the lost input value. Handling is the cost of dealing with waste after it occurs.')
    return ''


class Busy(Exception):
    pass

class LocalModel:
    def __init__(self, large=False):
        self.large = large
        self.lock = threading.Lock()
        self.runner = None
        self.timer = None
        atexit.register(self.close)

    def close(self):
        with self.lock:
            if self.runner:
                self.runner.stop()
                self.runner = None

    def generate(self, instructions, text, grammar):
        options = dict(model='local-pilot',messages=[
            dict(role='system',content=instructions),dict(role='user',content=text+' /no_think')],
            stream=False,max_tokens=12,temperature=0,
            chat_template_kwargs={'enable_thinking':False})
        options['grammar']=grammar
        code,data=engine.request(self.runner.port,self.runner.key,'/v1/chat/completions',options,timeout=75)
        if code!=200:
            raise RuntimeError('inference unavailable')
        choice=data['choices'][0]
        return choice['message']['content'].strip() if choice['finish_reason']=='stop' else ''

    def answer(self, question, previous, page, ar, memory=()):
        if not self.lock.acquire(blocking=False):
            raise Busy()
        try:
            if self.timer:
                self.timer.cancel()
            topic,prior=resolve(question,memory)
            raw='context'
            coaching=bool(prior and topic in MOVES and re.search(r'مثال|ببساطة|example|simplify|اعمل ايه بعدها|what next|اقلله|how can i verify|اتاكد منه',norm(question)))
            if not topic or coaching:
                if not self.runner or self.runner.proc.poll() is not None:
                    self.runner=engine.Pilot()
                    if self.large:
                        self.runner.start('Vulkan1',LARGE,PIN,17)
                    else:
                        self.runner.start('Vulkan1')
            if not topic:
                message=question
                if memory and len(question)<95 and re.search(r'^(?:طب|طيب|ليه|وبعدين|what about|why|how can i|and |can you explain)',question.lower()):
                    message='Earlier topics (old to new): '+', '.join(m.topic+' '+m.facet for m in memory)+'\nCurrent question: '+question
                elif previous and len(question)<60 and re.search(r'^(طب|طيب|وده|وكده|ليه|ازاي اتأكد|how can i check|what about|why\?)',question.lower()):
                    message='Previous: '+previous+'\nClassify this follow-up: '+question
                elif re.fullmatch(r'(?:اشرحلي|اشرح|فهمني|explain|help)(?: (?:ده|دي|الصفحة|this|this page))?[؟?]?',question.lower()):
                    message=question+' (current workspace: '+page+')'
                topic=self.generate(ROUTER,message,'root ::= '+' | '.join(map(json.dumps,GUIDE)))
                if topic not in GUIDE:
                    topic='unknown'
                raw=topic
                topic=specific_topic(question,'' if memory else previous,topic)
            route,arabic,english=GUIDE[topic]
            source=arabic if ar else english
            turn=describe(topic,question,prior,ar)
            hint={'time':'duration','mass':'mass','temperature':'temperature','columns':'csv'}.get(turn.facet,question)
            extra=detail(topic,hint,ar)
            source,extra=explain(turn,question,prior,source,extra)
            if coaching:
                follow=compose(turn,question,self.generate)
                if follow:
                    source,extra=follow,''
                    raw='coaching'
            return dict(memory=turn.model_dump(),raw=raw,topic=topic,route=route,guide=source,tip=extra,model='8B' if self.large else '4B')
        except Exception:
            if self.runner:
                self.runner.stop()
                self.runner=None
            raise
        finally:
            self.timer=threading.Timer(180,self.close)
            self.timer.daemon=True
            self.timer.start()
            self.lock.release()



