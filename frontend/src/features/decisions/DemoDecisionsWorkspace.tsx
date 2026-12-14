import { AlertTriangle, ArrowRight, CheckCircle2, Clock, Lock, Scale, ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import {
  BidiValue,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/DataDisplay';
import { Button } from '@/components/ui/FormControls';
import { ContractCapabilityBadge } from '@/components/ui/ContractCapabilityBadge';
import { MediaPosterSlot } from '@/components/ui/Media';
import { StatusBadge } from '@/components/ui/StatusBadge';

export default function DemoDecisionsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();

  const isAr = locale === 'ar';
  const [reviewNote, setReviewNote] = useState('');
  const [localDraftSaved, setLocalDraftSaved] = useState(false);

  const stages = [
    { num: '1', titleEn: 'ML Prediction', titleAr: '1. التنبؤ بالتعلم الآلي', descEn: 'Knitting waste 372.0 kg', descAr: 'هدر التريكو 372.0 kg', to: '/workspace/ml', done: true },
    { num: '2', titleEn: 'Business Analytics', titleAr: '2. التحليلات الاقتصادية', descEn: 'Indicative EGP 18,600.00', descAr: 'استرشادي EGP 18,600.00', to: '/workspace/analytics', done: true },
    { num: '3', titleEn: 'Operations Research', titleAr: '3. بحوث العمليات', descEn: 'Feasible schedule 46.0 h', descAr: 'جدول ممكن 46.0 h', to: '/workspace/optimization', done: true },
    { num: '4', titleEn: 'Integrated Decision', titleAr: '4. القرار المتكامل (CEI)', descEn: 'Awaiting human review', descAr: 'بانتظار مراجعة بشرية', to: '/workspace/decisions', done: false, active: true },
  ];

  const comparisonRows = [
    { labelEn: 'Predicted Waste', labelAr: 'الهدر المتوقع', base: '497.0 kg', alt: '372.0 kg', delta: '-125.0 kg (-25.2%)' },
    { labelEn: 'Indicative Waste Cost', labelAr: 'التكلفة الاسترشادية للهدر', base: 'EGP 24,850.00', alt: 'EGP 18,600.00', delta: '-EGP 6,250.00 (-25.2%)' },
    { labelEn: 'Makespan (Production Time)', labelAr: 'مدة الإنتاج (Makespan)', base: '48.0 h', alt: '46.0 h', delta: '-2.0 h (-4.2%)' },
    { labelEn: 'Resource Utilization', labelAr: 'استغلال الموارد', base: '92%', alt: '95%', delta: '+3.0 pp' },
  ];

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 11-integrated-decisions.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.decisions')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="contract_supported_provisional" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'مركز القرارات المتكاملة (CEI)' : 'Integrated Decision Center (CEI)'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'ربط أدلة ML وBA وOR في مقترح قرار واحد خاضع للمراجعة البشرية الإلزامية دون تشغيل آلي.'
                : 'Synthesize ML, BA, and OR evidence into an auditable decision proposal with mandatory human review.'}
            </p>
          </div>
          <StatusBadge tone="warning" label={t('status.pendingReview')} />
        </div>
      </MediaPosterSlot>

      {/* 4-Stage ML -> BA -> OR -> CEI Visual Pipeline */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {stages.map((st) => (
          <Link
            key={st.num}
            to={st.to}
            className="flex items-start justify-between gap-3 rounded-[var(--radius-card)] border p-4 transition-colors hover:border-[var(--brand-border)]"
            style={{
              backgroundColor: st.active ? 'var(--brand-tint)' : 'var(--surface)',
              borderColor: st.active ? 'var(--brand)' : 'var(--border)',
            }}
          >
            <div className="space-y-1">
              <div className="text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                {isAr ? st.titleAr : `${st.num}. ${st.titleEn}`}
              </div>
              <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                {isAr ? st.descAr : st.descEn}
              </div>
            </div>
            {st.done ? (
              <CheckCircle2 className="h-4 w-4 shrink-0" style={{ color: 'var(--status-success)' }} aria-hidden="true" />
            ) : (
              <Clock className="h-4 w-4 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
            )}
          </Link>
        ))}
      </div>

      {/* Main Proposal Comparison + Provenance */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-8">
          <CardHeader>
            <div className="space-y-1">
              <CardTitle>{isAr ? 'مقترح القرار المتكامل (تجريبي)' : 'Decision Proposal (Demonstration)'}</CardTitle>
              <CardDescription>
                {isAr
                  ? 'مقارنة خط الأساس بالبديل الافتراضي المتكامل بأرقام متسقة بالكامل.'
                  : 'Compare Baseline (Current Plan) against Hypothetical Alternative (Integrated Plan).'}
              </CardDescription>
            </div>
            <Scale className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-4">
            <TableContainer ariaLabel="Decision proposal comparison">
              <Table>
                <TableHead>
                  <tr>
                    <TableHeaderCell>{isAr ? 'المؤشر' : 'Indicator'}</TableHeaderCell>
                    <TableHeaderCell>{isAr ? 'خط الأساس' : 'Baseline (Current)'}</TableHeaderCell>
                    <TableHeaderCell>{isAr ? 'البديل المتكامل' : 'Hypothetical Alternative'}</TableHeaderCell>
                    <TableHeaderCell>{isAr ? 'الأثر التوضيحي' : 'Trade-off (Illustrative)'}</TableHeaderCell>
                  </tr>
                </TableHead>
                <TableBody>
                  {comparisonRows.map((r) => (
                    <TableRow key={r.labelEn}>
                      <TableCell className="font-semibold">{isAr ? r.labelAr : r.labelEn}</TableCell>
                      <TableCell><BidiValue>{r.base}</BidiValue></TableCell>
                      <TableCell
                        className="font-semibold"
                        style={{ backgroundColor: 'var(--brand-tint)' }}
                      >
                        <BidiValue>{r.alt}</BidiValue>
                      </TableCell>
                      <TableCell>
                        <BidiValue className="font-semibold" >
                          {r.delta}
                        </BidiValue>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>

            <div
              className="rounded-[var(--radius-btn)] border p-4 space-y-1"
              style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}
            >
              <div className="text-xs font-bold" style={{ color: 'var(--brand-text)' }}>
                {isAr ? 'التوصية المتكاملة (عرض اصطناعي)' : 'Integrated Recommendation (Synthetic Demo)'}
              </div>
              <p className="text-xs leading-relaxed" style={{ color: 'var(--text-primary)' }}>
                {isAr
                  ? 'يُوصى بإحالة الخطة المتكاملة للمراجعة التنفيذية والاعتماد البشري بناءً على اتساق نتائج ML وBA وOR. لا يترتب على هذه التوصية أي تشغيل تلقائي.'
                  : 'Submit the hypothetical integrated plan for human operational review based on aligned ML, BA, and OR synthetic evidence. No automatic actuation occurs.'}
              </p>
            </div>
          </CardContent>
        </Card>

        <Card className="xl:col-span-4">
          <CardHeader>
            <CardTitle>{isAr ? 'الأدلة وسلسلة المصدر' : 'Evidence & Provenance'}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {[
              { k: 'Dataset & Revision', v: 'Production_Batches_Q4 — v1.3 (128,640 rows)' },
              { k: 'Model & Qualification', v: 'RF_KnittingWaste v1.3 (Synthetic demo — unqualified)' },
              { k: 'Approved Economic Input', v: 'EcoInputs_Textile_Q1 v1.2 (EGP 50.00 / kg)' },
              { k: 'OR Solver Status', v: 'Feasible (Illustrative) · Time: 12.4 s' },
              { k: 'Human Review', v: 'Awaiting review · Authorization: Not granted' },
            ].map((item) => (
              <div
                key={item.k}
                className="rounded-[var(--radius-btn)] border p-3"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
              >
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{item.k}</div>
                <div className="mt-0.5 font-medium" style={{ color: 'var(--text-primary)' }}>
                  <BidiValue>{item.v}</BidiValue>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      {/* Bottom Review Timeline + Human Review Gate */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <Card className="lg:col-span-7">
          <CardHeader>
            <CardTitle>{isAr ? 'الخط الزمني لمراجعة القرار' : 'Decision Review Timeline'}</CardTitle>
          </CardHeader>
          <CardContent>
            <ol className="grid grid-cols-2 gap-3 sm:grid-cols-4 text-xs">
              {[
                { title: isAr ? 'تجهيز الأدلة' : 'Evidence Prep', sub: 'Jan 28, 10:24', done: true },
                { title: isAr ? 'مقترح القرار' : 'Proposal Built', sub: 'Jan 28, 11:05', done: true },
                { title: isAr ? 'المراجعة البشرية' : 'Human Review', sub: 'Pending', done: false },
                { title: isAr ? 'الاعتماد الرسمي' : 'Authorization', sub: 'Pending', done: false },
              ].map((step) => (
                <li
                  key={step.title}
                  className="rounded-[var(--radius-btn)] border p-3 space-y-1"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: step.done ? 'var(--brand-border)' : 'var(--border)' }}
                >
                  <div className="flex items-center gap-1.5 font-semibold" style={{ color: 'var(--text-primary)' }}>
                    {step.done ? (
                      <CheckCircle2 className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                    ) : (
                      <Clock className="h-3.5 w-3.5" style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
                    )}
                    <span>{step.title}</span>
                  </div>
                  <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                    <BidiValue>{step.sub}</BidiValue>
                  </div>
                </li>
              ))}
            </ol>
          </CardContent>
        </Card>

        <Card className="lg:col-span-5">
          <CardHeader>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
              <CardTitle>{isAr ? 'بوابة المراجعة البشرية' : 'Human Approval Interface'}</CardTitle>
            </div>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <label htmlFor="cei-review-note" className="block text-[11px]" style={{ color: 'var(--text-secondary)' }}>
              {isAr ? 'ملاحظات المراجع التشغيلي (مسودة محلية فقط)' : 'Operational review note (local draft preview only)'}
            </label>
            <textarea
              id="cei-review-note"
              rows={2}
              value={reviewNote}
              onChange={(e) => {
                setReviewNote(e.target.value);
                setLocalDraftSaved(false);
              }}
              placeholder={isAr ? 'أضف ملاحظة للمعاينة...' : 'Add reviewer rationale for local preview...'}
              className="w-full rounded-[var(--radius-btn)] border p-2.5 text-xs"
              style={{
                backgroundColor: 'var(--surface-subtle)',
                borderColor: 'var(--border)',
                color: 'var(--text-primary)',
              }}
            />

            <div className="flex flex-wrap items-center gap-2">
              <Button variant="secondary" size="sm" onClick={() => setLocalDraftSaved(true)}>
                <span>{isAr ? 'حفظ مسودة محلية' : 'Save local draft'}</span>
                <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
              </Button>
              <Button variant="primary" size="sm" disabled title="recordOperationalReview gated pending API freeze">
                <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{isAr ? 'تسجيل الاعتماد (غير متاح)' : 'Submit review (Integration pending)'}</span>
              </Button>
            </div>

            {localDraftSaved && (
              <p role="status" className="text-[11px]" style={{ color: 'var(--status-info)' }}>
                {isAr ? 'تم حفظ المسودة محليًا في المتصفح فقط — لم يُعتمد أي تغيير تشغيلي.' : 'Draft saved in browser state only — no backend review or plant actuation was submitted.'}
              </p>
            )}

            <div
              className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-2.5 text-[11px]"
              style={{ backgroundColor: 'var(--status-warning-bg)', borderColor: 'var(--status-warning-border)', color: 'var(--status-warning)' }}
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                {isAr
                  ? 'لا يوجد تشغيل آلي: أي تغيير تشغيلي يتطلب اعتمادًا بشريًا صريحًا بعد المراجعة.'
                  : 'No automatic actuation: every operational change requires explicit human authorization.'}
              </span>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
