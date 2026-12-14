import {
  ArrowRight,
  Calendar,
  Clock,
  DollarSign,
  Factory,
  FlaskConical,
  Gauge,
  Layers,
  Lock,
  Scale,
  ShieldCheck,
  TrendingDown,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { demoAdapter } from '@/adapters/demo/demoAdapter';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { BidiValue } from '@/components/ui/BidiValue';
import { Button } from '@/components/ui/Button';
import { Card, CardContent } from '@/components/ui/Card';
import { ContractCapabilityBadge } from '@/components/ui/ContractCapabilityBadge';
import { MediaPosterSlot } from '@/components/ui/MediaPosterSlot';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { ExecutiveHighlightsCard } from '@/features/overview/ExecutiveHighlightsCard';
import { FactoriesGlanceCard } from '@/features/overview/FactoriesGlanceCard';
import { PredictiveAnalyticsChart } from '@/features/overview/PredictiveAnalyticsChart';
import { RecentScientificResultsCard } from '@/features/overview/RecentScientificResultsCard';
import { ScientificStatesDialog } from '@/features/overview/ScientificStatesDialog';

function formatMoney(amount: string, currency: string): string {
  const num = Number(amount);
  const formatted = Number.isFinite(num)
    ? num.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : amount;
  return `${currency} ${formatted}`;
}

function LiveExecutiveOverview() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const {
    session,
    organizations,
    activeOrgId,
    activeFactory,
    datasets,
    activeReadiness,
    activeModel,
    activePrediction,
    activeFinancialResult,
    activeOptimizationResult,
    activeCeiDecision,
    lastOperationalReview,
    trackedJobs,
  } = useLiveApi();

  const isAr = locale === 'ar';
  const simple=import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science';
  const orgName = organizations.find((o) => o.organization_id === activeOrgId)?.name ?? (activeOrgId || '—');

  return (
    <div className="space-y-5 tm-enter" data-testid="live-overview-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('overview.title')}>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'مساحة المخبز' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Bakery workspace' : 'Live API · Synthetic')} />
              {session && <StatusBadge tone="success" label={session.display_name} />}
            </div>
            <h1 className="text-2xl sm:text-[1.95rem] font-bold tracking-[-0.025em]" style={{ color: 'var(--text-primary)' }}>
              {simple?(isAr?'عايز تعمل إيه؟':'What would you like to do?'):t('overview.title')}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'اختار المصنع الأول. لو عندك نموذج مفعّل، افتح توقع الفاقد مباشرة.'
                : 'Choose your factory first. Already have an active model? Go straight to waste forecasts.'}
            </p>
          </div>
          <div className="tm-glass-pill flex flex-col gap-1 px-3.5 py-2.5 text-xs">
            <span className="text-[10px] uppercase tracking-[0.14em]" style={{ color: 'var(--text-secondary)' }}>
              {isAr?'المصنع الحالي':'Current factory'}
            </span>
            <span className="font-semibold">{orgName} / {activeFactory?.name ?? (isAr?'اختر مصنعًا':'Select factory')}</span>
          </div>
        </div>
      </MediaPosterSlot>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {(simple?[
          {label:isAr?'المصنع':'Factory', val:isAr?'اختيار المصنع':'Choose factory',sub:isAr?'تأكد من اسم المصنع قبل رفع الملفات.':'Check the factory before uploading a file.',to:'/workspace/factories'},
          {label:isAr?'لأول مرة':'First time',val:isAr?'تجهيز بيانات التدريب':'Prepare training data',sub:isAr?'ارفع دفعات سابقة بالفاقد الفعلي وراجع الوحدات.':'Upload past batches with measured waste and check units.',to:'/workspace/datasets'},
          {label:isAr?'قبل الإنتاج':'Before production',val:isAr?'توقع الفاقد':'Waste forecast',sub:isAr?'توقع الفاقد وقارن تكلفة البدائل قبل التشغيل.':'Estimate waste and compare options before production.',to:'/workspace/ml'},
          {label:isAr?'هذه الجلسة':'This session',val:isAr?'متابعة المهام':'Track activity',sub:isAr?'تابع التنفيذ واعرف أي مهام محتاجة تدخل.':'Check progress and see what needs attention.',to:'/workspace/jobs'}
        ]:[
          {
            label: 'Datasets & Readiness',
            val: activeReadiness ? activeReadiness.engine_status : `${datasets.length} datasets`,
            sub: activeReadiness ? `assessed: ${activeReadiness.assessed_revision_id.slice(0, 8)}…` : 'Run Data Workspace',
            to: '/workspace/datasets',
          },
          {
            label: activeModel?.model_status === 'active' ? 'Active ML Model' : 'ML Model',
            val: activeModel ? (activeModel.model_status ?? 'candidate') : 'Not loaded',
            sub: activePrediction ? `${activePrediction.rows.length} prediction rows` : 'Train & activate in ML Studio',
            to: '/workspace/ml',
          },
          {
            label: 'Indicative Valuation (BA)',
            val: activeFinancialResult?.indicative_amount
              ? `${activeFinancialResult.indicative_amount.amount} ${activeFinancialResult.indicative_amount.currency}`
              : 'Not loaded',
            sub: activeFinancialResult ? `origin: ${activeFinancialResult.origin}` : 'Indicative only (no observed savings)',
            to: '/workspace/analytics',
          },
          {
            label: 'OR & CEI Decision Gate',
            val: lastOperationalReview
              ? `Reviewed: ${lastOperationalReview.decision}`
              : activeCeiDecision
                ? activeCeiDecision.status
                : activeOptimizationResult
                  ? (activeOptimizationResult.solver_status ?? activeOptimizationResult.decision_standing)
                  : 'Pending',
            sub: `${trackedJobs.length} live jobs tracked`,
            to: '/workspace/decisions',
          },
        ]).map((kpi) => (
          <Link key={kpi.label} to={kpi.to} className="block">
            <Card className="tm-card-interactive h-full">
              <CardContent className="pt-4 pb-4 space-y-2">
                <div className="flex items-center justify-between text-xs" style={{ color: 'var(--text-secondary)' }}>
                  <span>{kpi.label}</span>
                  <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                </div>
                <div className="text-lg font-bold break-words" style={{ color: 'var(--text-primary)' }}>
                  <BidiValue mono={!simple}>{kpi.val}</BidiValue>
                </div>
                <div className="text-sm leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                  {kpi.sub}
                </div>
              </CardContent>
            </Card>
          </Link>
        ))}
      </div>
    </div>
  );
}

export function ExecutiveOverviewPage() {
  const { runtimeMode } = useLiveApi();
  if (runtimeMode === 'live') {
    return <LiveExecutiveOverview />;
  }
  return <DemoExecutiveOverview />;
}

function DemoExecutiveOverview() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();
  const [statesOpen, setStatesOpen] = useState(false);

  const isAr = locale === 'ar';
  const overview = demoAdapter.getExecutiveOverview(activeFactory.factoryId);
  // In isolated Demo Mode, live job submission is always explicitly disabled
  const submitUnavailable = true;
  const factoryName = isAr ? overview.activeFactory.nameAr : overview.activeFactory.nameEn;

  return (
    <div className="space-y-5">
      {/* Liquid Glass Industrial Hero Banner matching 05-executive-overview.jpg & 15-light-mode.jpg */}
      <MediaPosterSlot kind={overview.activeFactory.sector} alt={factoryName}>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-4 min-w-0">
            <div className="flex items-center gap-3.5">
              <span className="tm-icon-well h-11 w-11 shrink-0">
                <Layers className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
              </span>
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge tone="brand" label={t('common.demoData')} />
                  <ContractCapabilityBadge classification="preview_only" />
                </div>
                <h1
                  className="text-2xl sm:text-[1.95rem] font-bold tracking-[-0.025em] leading-tight"
                  style={{ color: 'var(--text-primary)' }}
                >
                  {t('overview.title')}
                </h1>
                <p className="text-xs sm:text-sm leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                  {t('overview.subtitle')}
                </p>
              </div>
            </div>

            <div
              className="tm-glass-pill hidden xl:flex flex-col gap-1 px-3.5 py-2.5"
            >
              <span
                className="text-[10px] font-semibold uppercase tracking-[0.14em]"
                style={{ color: 'var(--text-secondary)' }}
              >
                {isAr ? 'السياق الحالي' : 'CURRENT CONTEXT'}
              </span>
              <span className="flex items-center gap-2 text-xs font-semibold" style={{ color: 'var(--text-primary)' }}>
                <Factory className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                <span>
                  {t(`sectors.${overview.activeFactory.sector}`)} / {factoryName}
                </span>
              </span>
              <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                {t('common.demoDataNotice')}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className="tm-glass-pill hidden md:inline-flex items-center gap-2 px-3 py-1.5 text-xs"
              style={{ color: 'var(--text-primary)' }}
            >
              <Calendar className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
              <span className="font-medium">
                {isAr ? 'نطاق العرض: 8 أسابيع (W1–W8)' : 'Window: W1 – W8 (Demo)'}
              </span>
            </span>

            <Button
              variant="secondary"
              size="md"
              onClick={() => setStatesOpen(true)}
              data-testid="open-states-dialog"
            >
              <FlaskConical className="h-4 w-4" aria-hidden="true" />
              <span>{t('overview.inspectStates')}</span>
            </Button>

            <Button
              variant="primary"
              size="md"
              disabled={submitUnavailable}
              title="Isolated Demo Mode — switch to Live API to submit real jobs"
              data-testid="submit-job-unavailable"
            >
              <Lock className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t('overview.newAnalysisUnavailable')}</span>
            </Button>
          </div>
        </div>
      </MediaPosterSlot>

      {/* 4 Primary Executive KPI Cards — Liquid Glass & Crimson Icon Wells matching 05-executive-overview.jpg */}
      <section aria-label="Executive KPI Summary" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {/* KPI 1: Predicted Waste */}
        <Card className="tm-card-interactive">
          <CardContent className="pt-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-2.5 text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                <span className="tm-icon-well h-7 w-7 shrink-0">
                  <TrendingDown className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                </span>
                <span>{t('overview.kpi.predictedWaste.title')}</span>
              </span>
              <StatusBadge tone="success" label={overview.kpis.predictedWaste.deltaPct} />
            </div>

            <div className="text-[1.95rem] font-bold tracking-[-0.03em] leading-none" style={{ color: 'var(--text-primary)' }}>
              <BidiValue>
                {overview.kpis.predictedWaste.value} {overview.kpis.predictedWaste.unit}
              </BidiValue>
            </div>

            <div className="space-y-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <div>
                {t('overview.kpi.predictedWaste.vsBaseline')}{' '}
                <BidiValue className="font-semibold">
                  {overview.kpis.predictedWaste.baselineValue} {overview.kpis.predictedWaste.unit}
                </BidiValue>
              </div>
              <div className="text-[11px]">{t('overview.kpi.predictedWaste.subtitle')}</div>
            </div>
          </CardContent>
        </Card>

        {/* KPI 2: Indicative Cost Impact */}
        <Card className="tm-card-interactive">
          <CardContent className="pt-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-2.5 text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                <span className="tm-icon-well h-7 w-7 shrink-0">
                  <DollarSign className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                </span>
                <span>{t('overview.kpi.indicativeValue.title')}</span>
              </span>
              <StatusBadge tone="success" label={overview.kpis.indicativeValue.deltaPct} />
            </div>

            <div className="text-[1.8rem] font-bold tracking-[-0.03em] leading-none" style={{ color: 'var(--text-primary)' }}>
              <BidiValue>
                {formatMoney(
                  overview.kpis.indicativeValue.projectedCost.amount,
                  overview.kpis.indicativeValue.projectedCost.currency,
                )}
              </BidiValue>
            </div>

            <div className="space-y-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <div>
                {t('overview.kpi.indicativeValue.avoidedPrefix')}:{' '}
                <BidiValue className="font-semibold">
                  {formatMoney(
                    overview.kpis.indicativeValue.avoidedCost.amount,
                    overview.kpis.indicativeValue.avoidedCost.currency,
                  )}
                </BidiValue>
              </div>
              <div className="text-[11px]">{t('overview.kpi.indicativeValue.subtitle')}</div>
            </div>
          </CardContent>
        </Card>

        {/* KPI 3: Hypothetical Makespan */}
        <Card className="tm-card-interactive">
          <CardContent className="pt-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-2.5 text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                <span className="tm-icon-well h-7 w-7 shrink-0">
                  <Clock className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                </span>
                <span>{t('overview.kpi.makespan.title')}</span>
              </span>
              <StatusBadge tone="info" label={overview.kpis.hypotheticalMakespan.deltaPct} />
            </div>

            <div className="text-[1.95rem] font-bold tracking-[-0.03em] leading-none" style={{ color: 'var(--text-primary)' }}>
              <BidiValue>
                {overview.kpis.hypotheticalMakespan.value} {overview.kpis.hypotheticalMakespan.unit}
              </BidiValue>
            </div>

            <div className="space-y-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <div>
                {t('overview.kpi.makespan.vsBaseline')}{' '}
                <BidiValue className="font-semibold">
                  {overview.kpis.hypotheticalMakespan.baselineValue} {overview.kpis.hypotheticalMakespan.unit}
                </BidiValue>
              </div>
              <div className="text-[11px]">{t('overview.kpi.makespan.subtitle')}</div>
            </div>
          </CardContent>
        </Card>

        {/* KPI 4: Pending Human Review */}
        <Card className="tm-card-interactive">
          <CardContent className="pt-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-2.5 text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                <span className="tm-icon-well h-7 w-7 shrink-0">
                  <Scale className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                </span>
                <span>{t('overview.kpi.pendingDecisions.title')}</span>
              </span>
              <StatusBadge tone="warning" label={t('status.pendingReview')} />
            </div>

            <div className="flex items-baseline gap-2 leading-none">
              <span className="text-[1.95rem] font-bold tracking-[-0.03em]" style={{ color: 'var(--text-primary)' }}>
                <BidiValue>0{overview.kpis.pendingDecisions.count}</BidiValue>
              </span>
              <span className="text-sm font-medium" style={{ color: 'var(--text-secondary)' }}>
                {t('overview.kpi.pendingDecisions.unit')}
              </span>
            </div>

            <div className="space-y-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <div className="flex items-center gap-1.5">
                <Layers className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{t('overview.kpi.pendingDecisions.subtitle')}</span>
              </div>
            </div>
          </CardContent>
        </Card>
      </section>

      {/* Middle Analytical Grid: Predictive Chart + Factories at a Glance */}
      <section className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="min-w-0 xl:col-span-6">
          <PredictiveAnalyticsChart
            wasteTrend={overview.wasteTrend}
            costTrend={overview.costTrend}
            deltaPct={overview.kpis.predictedWaste.deltaPct}
          />
        </div>
        <div className="min-w-0 xl:col-span-6">
          <FactoriesGlanceCard factories={overview.factories} />
        </div>
      </section>

      {/* Secondary Operational & Scientific Governance KPI Strip matching 05-executive-overview.jpg */}
      <section
        aria-label={isAr ? 'مؤشرات الحوكمة والتشغيل الثانوية' : 'Secondary Operational & Governance Indicators'}
        className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4"
      >
        <Card className="tm-card-interactive">
          <CardContent className="pt-4 pb-4 flex items-center justify-between gap-3">
            <div className="space-y-1">
              <span className="flex items-center gap-2 text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                <Gauge className="h-4 w-4 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                <span>{isAr ? 'استغلال الموارد (تجريبي)' : 'Resource Utilization'}</span>
              </span>
              <div className="text-2xl font-bold tracking-[-0.025em]" style={{ color: 'var(--text-primary)' }}>
                <BidiValue>95.0%</BidiValue>
              </div>
            </div>
            <StatusBadge tone="success" label="+3.0 pp" />
          </CardContent>
        </Card>

        <Card className="tm-card-interactive">
          <CardContent className="pt-4 pb-4 flex items-center justify-between gap-3">
            <div className="space-y-1">
              <span className="flex items-center gap-2 text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                <ShieldCheck className="h-4 w-4 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                <span>{isAr ? 'تحقق النموذج (Hold-out R²)' : 'Validation R² (Demo)'}</span>
              </span>
              <div className="text-2xl font-bold tracking-[-0.025em]" style={{ color: 'var(--text-primary)' }}>
                <BidiValue>0.884</BidiValue>
              </div>
            </div>
            <StatusBadge tone="info" label="MAE 4.87 kg" />
          </CardContent>
        </Card>

        <Card className="tm-card-interactive">
          <CardContent className="pt-4 pb-4 flex items-center justify-between gap-3">
            <div className="space-y-1">
              <span className="flex items-center gap-2 text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                <DollarSign className="h-4 w-4 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                <span>{isAr ? 'سعر الوحدة المعتمد' : 'Approved Unit Cost'}</span>
              </span>
              <div className="text-lg font-bold tracking-[-0.02em] whitespace-nowrap" style={{ color: 'var(--text-primary)' }}>
                <BidiValue>EGP 50.00 / kg</BidiValue>
              </div>
            </div>
            <StatusBadge tone="brand" label="Decimal" />
          </CardContent>
        </Card>

        <Card className="tm-card-interactive">
          <CardContent className="pt-4 pb-4 flex items-center justify-between gap-3">
            <div className="space-y-1">
              <span className="flex items-center gap-2 text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                <FlaskConical className="h-4 w-4 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                <span>{isAr ? 'سياسة الامتناع العلمي' : 'Abstention Semantics'}</span>
              </span>
              <div className="text-xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
                <BidiValue mono>SQL NULL</BidiValue>
              </div>
            </div>
            <StatusBadge tone="warning" label={isAr ? 'بدون صفر' : 'Never Zero'} />
          </CardContent>
        </Card>
      </section>

      {/* Bottom Operational Grid: Recent Scientific Results + Executive Highlights */}
      <section className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="min-w-0 xl:col-span-8">
          <RecentScientificResultsCard executions={overview.recentExecutions} />
        </div>
        <div className="min-w-0 xl:col-span-4">
          <ExecutiveHighlightsCard sector={overview.activeFactory.sector} />
        </div>
      </section>

      {/* Native <dialog> Semantic States Showcase */}
      <ScientificStatesDialog
        open={statesOpen}
        onOpenChange={setStatesOpen}
        predictionSamples={overview.predictionSamples}
      />
    </div>
  );
}
