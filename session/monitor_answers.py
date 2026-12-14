"""Grounded read-only replies. Model and browser never supply monitoring numbers."""

import re


def matches(data):
    q = data.question.casefold().strip(" .?!؟")
    if re.search(
        r"تنبيه|تنبيهات|إنذار|انذار|الورديات|الوردية|الخطوط|تحذير|warnings?|alerts?|shifts?|production lines?|انحراف|الدريفت|دريفت|ثقة|ثقه|أداء المصنع|اداء المصنع|مراقبة المصنع|drift|confidence|factory performance|factory monitor|shadow coverage",
        q,
    ):
        return True
    return bool(
        data.memory
        and data.memory[-1].topic == "monitor"
        and re.fullmatch(
            r"(?:طيب )?(?:ليه|وضح|اشرح اكتر|اعمل ايه|أعمل إيه|بالانجليزي|بالعربي|why|explain|تكلفتها كام|بكام|how much|what next|what should i do|what caused it|ايه السبب|إيه السبب|ايه الاجراءات|in english|in arabic)",
            q,
        )
    )


def explain(m, ar, question=""):
    def t(a, b):
        return a if ar else b

    d = m["drift"]
    l = m["levels"]
    state = d["state"]
    label = {
        "insufficient": t(
            "القياسات غير كافية للحكم على الانحراف", "Insufficient measurements to assess drift"
        ),
        "stable": t("لم تظهر إشارة انحراف في الفترة دي", "No drift signal in this window"),
        "mix": t("تغيّر مزيج المنتجات عن بيانات التدريب", "Product mix differs from training"),
        "bias": t("انحياز عام في التقديرات", "Factory-wide bias"),
        "warning": t("انحياز مبكر يستحق المراجعة", "Early bias warning"),
        "noise": t("تشتت الأخطاء مرتفع", "High error dispersion"),
        "local": t("انحراف في مجموعات محددة", "Localized drift"),
    }[state]
    n = m["batches"]
    if state=="stable" and d["warnings"]:
        label=t("متابعة مبكرة دون بلوغ حد الانحراف","Early watch below the drift threshold")
    facts = [
        t(
            f"آخر {m['runs']} تشغيلات، منها {m['snapshots']} تحت المراقبة. من {n} دفعة فريدة، أصدر النموذج الأساسي {m['official']} تقديرًا والتجريبي {m['shadow']}.",
            f"Latest {m['runs']} runs, {m['snapshots']} monitored. Of {n} unique batches, original models estimated {m['official']} and shadow {m['shadow']}.",
        ),
        t(
            f"الثقة الحالية للتجريبي فقط · عالية {l['high']}، متوسطة {l['moderate']}، منخفضة {l['low']}، غير محددة {l['unknown']}، محجوبة {l['blocked']}، تحتاج معايرة {l['recalibrate']}.",
            f"Current shadow bands · high {l['high']}, moderate {l['moderate']}, low {l['low']}, unknown {l['unknown']}, blocked {l['blocked']}, recalibration {l['recalibrate']}.",
        ),
        t(
            f"{label}. آخر ٣ أيام مكتملة بتوقيت UTC فيها {d['samples']} مقارنة مؤهلة. استبعدنا {m['exercises']} تمارين.",
            f"{label}. {d['samples']} eligible pairs over the last three complete UTC days. Excluded {m['exercises']} exercises.",
        ),
    ]
    if m["paired"]:
        facts.append(
            t(
                f"متوسط الخطأ المطلق على {m['paired']} دفعة مشتركة · الأساسي {m['mae'][0]} كجم والتجريبي {m['mae'][1]} كجم.",
                f"Mean absolute error on {m['paired']} shared batches · original {m['mae'][0]} kg and shadow {m['mae'][1]} kg.",
            )
        )
    for a in [a for a in d["alerts"] if a["dim"]=="product"][:3]:
        dim = {
            "product": t("المنتج", "Product"),
            "line": t("الخط", "Line"),
            "shift": t("الوردية", "Shift"),
        }[a["dim"]]
        facts.append(
            t(
                f"{dim} {a['value']} · وسيط الفرق {a['pp']} نقطة مئوية على {a['n']} دفعة.",
                f"{dim} {a['value']} · median gap {a['pp']} percentage points over {a['n']} batches.",
            )
        )
    if state == "insufficient":
        guide = t(
            "افتح كل توقع قبل الإنتاج، وسجّل الوزن الفعلي بعد الإنتاج لكل دفعة جديدة. نحتاج 45 مقارنة على الأقل موزعة على آخر 3 أيام مكتملة، منها 12 على الأقل في آخر يوم. غياب القياس لا يثبت الاستقرار.",
            "Open each forecast before production and record actual waste afterwards. We need 45 paired readings across all three completed days, at least 12 on the last day. Missing data does not prove stability.",
        )
    else:
        guide = t(
            "راجع الأوزان والوحدات ومزيج المنتجات قبل اتخاذ قرار. الفرق الموجب يعني أن الفاقد المسجل أعلى من المتوقع. الثقة مؤشر متابعة وليست ضمانًا أو أمرًا بتغيير النموذج.",
            "Check weights, units and product mix. Positive gaps mean reported waste exceeded the shadow estimate. Bands are monitoring signals, not guarantees or model changes.",
        )
    dim = (
        "shift"
        if re.search("وردي|shift", question, re.I)
        else "line"
        if re.search(r"الخط(?:وط)?\b|\blines?\b", question, re.I)
        else None
    )
    if re.search("وردي|shift", question, re.I) and re.search(r"الخط(?:وط)?\b|\blines?\b", question, re.I):
        dim = None
    warnings = [w for w in d["warnings"] if not dim or w["dim"] == dim]
    checks = sum(v for k, v in d["checks"].items() if not dim or k == dim)
    if warnings:
        facts.append(
            t(
                f"تنبيهات المتابعة المبكرة والانحراف: {len(warnings)}. أهمها بالترتيب",
                f"Watch and drift signals: {len(warnings)}. Top priorities",
            )
        )
        for w in warnings[:3]:
            kind = t("خط", "Line") if w["dim"] == "line" else t("وردية", "Shift")
            tag = (
                t("انحراف", "Drift")
                if w["severity"] == "alert"
                else t("متابعة مبكرة", "Early watch")
            )
            facts.append(
                t(
                    f"{tag} · {kind} {w['value']} · وسيط فرق الفاقد عن التوقع {w['pp']:+} نقطة مئوية من الإنتاج المخطط، والفرق عن باقي المجموعة {w['gap']:+} نقطة. الاتجاه متكرر في {w['aligned']} من {w['n']} دفعة، والإشارة ظهرت في {w['streak']} من آخر 3 نوافذ متتالية.",
                    f"{tag} · {kind} {w['value']} · median actual minus shadow {w['pp']:+} pp of planned output, {w['gap']:+} pp vs peers. {w['aligned']}/{w['n']} batches aligned across the current window. Signal in {w['streak']} consecutive windows.",
                )
            )
        actions = []
        if any(w["dim"] == "line" for w in warnings):
            actions.append(
                t(
                    "قارن نفس المنتج على خطوط مختلفة وراجع سجلات الوزن والمعايرة وتغيير المنتج.",
                    "Compare the same product across lines. Check weighing, calibration and changeover logs.",
                )
            )
        if any(w["dim"] == "shift" for w in warnings):
            actions.append(
                t(
                    "قارن الورديات لنفس المنتج والخط وراجع تسليم الوردية وتوقيت تسجيل الأوزان.",
                    "Match product and line across shifts. Review handovers and weighing timestamps.",
                )
            )
        guide = " ".join(
            actions
            + [
                t(
                    "الإشارة فرق إحصائي. السبب الفعلي محتاج تحقق بشري. لم يتم تغيير النموذج أو التشغيل.",
                    "The signal is statistical. Verify causes with a human reviewer. No model or operational change was made.",
                )
            ]
        )
    elif state != "insufficient":
        facts.append(
            t(
                f"لا توجد إشارة محلية ضمن {checks} مجموعات قابلة للمقارنة."
                if checks
                else "لا توجد مجموعات مؤهلة للمقارنة المحلية.",
                f"No local signal among {checks} comparable groups."
                if checks
                else "No groups qualify for a local comparison.",
            )
        )
    return dict(
        topic="monitor",
        route="ml",
        raw="monitor",
        model="",
        guide=guide,
        tip="",
        facts=facts,
        needsSelection=False,
        memory=dict(topic="monitor", facet=dim or "general", row=None, language="ar" if ar else "en"),
    )
