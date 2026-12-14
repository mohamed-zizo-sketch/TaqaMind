"""Bilingual investigation guidance from verified monitor facts."""

import re


def requested(q):
    return bool(
        re.search(
            r"root cause|\brca\b|investigat|why .*waste|excess waste|waste increase|أسباب|اسباب|سبب (?:زيادة|الفاقد)|التحقيق|زيادة الفاقد|أولويات|اولويات|تكلفة الزيادة|تحليل الفاقد",
            q,
            re.I,
        )
    )


def answer(report, ar):
    r = report["investigation"]

    def t(a, b):
        return a if ar else b

    facts = [
        t(
            f"آخر 28 يومًا مكتملًا · {r['samples']} دفعة مؤهلة، منها {r['priced']} بسعر متاح. مجموعات قابلة للمقارنة: {r['checks']}.",
            f"Last 28 complete days · {r['samples']} eligible batches, {r['priced']} with rates. Comparable groups: {r['checks']}.",
        )
    ]
    labels = {
        "line": t("خط", "Line"),
        "product": t("منتج", "Product"),
        "shift": t("وردية", "Shift"),
    }
    actions = {
        "line": t(
            "قارن نفس المنتج والوردية بين الخطوط. راجع معايرة الميزان وفاقد تغيير المنتج وسجلات التوقف.",
            "Compare lines for the same product and shift. Check scale calibration, changeover waste and stoppage logs.",
        ),
        "shift": t(
            "ثبّت الخط والمنتج وقارن تسجيل الأوزان وتوقيت التسليم بين الورديات.",
            "Hold line and product fixed. Compare weighing records and handover times across shifts.",
        ),
        "product": t(
            "قارن المنتجات على نفس الخط والوردية. راجع مواصفات الخامة وأوزان الوصفة وسجلات الرفض.",
            "Compare products on the same line and shift. Check material specifications, recipe weights and rejection logs.",
        ),
    }
    if not r["checks"]:
        guide = t(
            "مفيش بيانات كفاية لتحديد أولوية. سجّل الفاقد الفعلي بعد الإنتاج لدفعات لها توقع مسبق، ووفّر مجموعات مماثلة.",
            "Not enough matched data to rank suspects. Log actual waste after production for previously forecast batches and collect comparable groups.",
        )
    elif not r["findings"]:
        guide = t(
            "لم تتجاوز أي مجموعة شروط التحقيق. راجع الاتجاه العام للمصنع أيضًا.",
            "No group passed the investigation thresholds. Check factory-wide trends as well.",
        )
    else:
        for a in r["findings"][:3]:
            cost = (
                t("تكلفة غير متاحة", "Cost unavailable") if a["egp"] is None else a["egp"] + " EGP"
            )
            name = labels[a["dim"]] + " " + a["value"]
            facts.append(
                t(
                    f"{name} · فرق الفاقد عن التوقع أعلى من المجموعات المماثلة بـ {a['pp']} نقطة مئوية. {a['aligned']} من {a['n']} دفعة في نفس الاتجاه. صافي الزيادة مقابل التجريبي {a['kg']} كجم · {cost}.",
                    f"{name} · waste error exceeds matched peers by {a['pp']} pp. {a['aligned']} of {a['n']} aligned. Net excess vs shadow {a['kg']} kg · {cost}.",
                )
            )
        guide = actions[r["findings"][0]["dim"]] + t(
            " دي فرضيات للتحقق. التكلفة تقديرية من سعر الخامة والمعالجة لكل توقع. المجموعات ممكن تتداخل، فلا تجمع المبالغ أو تعتبرها وفرًا.",
            " These are leads to verify. Estimates use saved material and handling rates per forecast. Groups may overlap. Do not sum costs or claim savings.",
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
        memory=dict(topic="monitor", facet="rca", row=None, language="ar" if ar else "en"),
    )
