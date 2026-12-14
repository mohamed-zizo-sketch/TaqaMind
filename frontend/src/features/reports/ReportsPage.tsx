import { lazy } from 'react';
import { WorkspaceMode } from '@/app/RouteWrapper';
import { Lock } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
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
import { MediaPosterSlot } from '@/components/ui/Media';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { TaqaMindLogo } from '@/components/ui/TaqaMindLogo';

const DemoReportsWorkspace = lazy(() => import('./DemoReportsWorkspace'));

function LiveReportsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const {
    activeOrgId,
    activeFactory,
    activeDataset,
    activeRevisionId,
    activeMappingApproval,
    activeReadiness,
    activeModel,
    lastActivation,
    activePrediction,
    activeFinancialResult,
    activeOptimizationResult,
    activeCeiDecision,
    lastOperationalReview,
  } = useLiveApi();

  const isAr = locale === 'ar';

  if(import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science'){
    const tr=(ar:string,en:string)=>isAr?ar:en;
    const absent=tr('غير متاح في هذه الجلسة','Not loaded in this session');
    const items=[
      [tr('ملف التدريب','Training file'),activeDataset?.filename,activeRevisionId],
      [tr('ربط الأعمدة والوحدات','Columns and units'),activeMappingApproval?tr('تم الاعتماد','Approved'):null,activeMappingApproval?.approval_id],
      [tr('جاهزية البيانات','Readiness'),activeReadiness?.engine_status==='ready'?tr('جاهزة','Ready'):activeReadiness?.engine_status,activeReadiness?.assessed_revision_id],
      [tr('النموذج','Model'),activeModel?.model_status==='active'?tr('مفعّل','Active'):activeModel?.model_status,activeModel?.model_id],
      [tr('آخر تنبؤ مفتوح','Last forecast opened'),activePrediction?tr('دفعات في الصفحة الحالية','Batches on current page')+' · '+activePrediction.rows.length:null,activePrediction?.prediction_id],
    ];
    return <section className="space-y-5" data-testid="live-reports-workspace">
      <h1 className="text-2xl font-bold">{tr('نتائج الجلسة','Session results')}</h1>
      <p>{activeFactory?.name} · {tr('هنا آخر بيانات اتفتحت في الجلسة دي لكل خطوة. ممكن تكون من عمليات مختلفة.','Each step shows what you last opened this session. Steps may refer to different runs.')}</p>
      <div className="grid gap-4 sm:grid-cols-2">{items.map(([title,value,reference])=>
        <Card key={title}><CardContent className="py-5 space-y-2"><h2 className="font-semibold">{title}</h2>
          <p>{value||absent}</p>
          {reference&&<details><summary className="cursor-pointer">{tr('الرقم المرجعي','Reference')}</summary><bdi>{reference}</bdi></details>}
        </CardContent></Card>)}</div>
      <a href="/workspace/ml" className="inline-block underline underline-offset-4">{tr('فتح التوقعات المحفوظة ومقارنة الدفعات','View saved forecasts and compare batches')}</a>
      <p>{tr('التوقعات تقديرية. التصدير وقياس الوفر المالي غير متاحين هنا.','Forecasts are estimates. Exports and measured savings are unavailable here.')}</p>
    </section>
  }

  const evidenceRows = [
    {
      stage: '1. Dataset & Revision',
      id: activeDataset?.dataset_id ?? activeRevisionId ?? 'Not executed in session',
      detail: activeRevisionId ? `latest_revision_id: ${activeRevisionId}` : '—',
      standing: activeDataset ? `synthetic · ${activeDataset.mode}` : '—',
    },
    {
      stage: '2. Column & Unit Mapping',
      id: activeMappingApproval?.approval_id ?? 'Not executed in session',
      detail: activeMappingApproval ? `spec_sha256: ${activeMappingApproval.spec_sha256}` : '—',
      standing: activeMappingApproval ? 'approved' : '—',
    },
    {
      stage: '3. Scientific Readiness',
      id: activeReadiness?.assessed_revision_id ?? 'Not executed in session',
      detail: activeReadiness ? `engine_status: ${activeReadiness.engine_status}` : '—',
      standing: activeReadiness ? activeReadiness.engine_status : '—',
    },
    {
      stage: '4. ML Model & Human Activation',
      id: activeModel?.model_id ?? 'Not executed in session',
      detail: lastActivation
        ? `transition_id: ${lastActivation.transition_id} · gen ${lastActivation.active_generation}`
        : activeModel
          ? `model_status: ${activeModel.model_status ?? 'candidate'}`
          : '—',
      standing: activeModel?.qualification ?? '—',
    },
    {
      stage: '5. Prediction Execution',
      id: activePrediction?.prediction_id ?? 'Not executed in session',
      detail: activePrediction
        ? `${activePrediction.rows.length} rows · ${activePrediction.rows.filter((r) => r.value === null).length} SQL NULL abstentions`
        : '—',
      standing: activePrediction?.qualification ?? '—',
    },
    {
      stage: '6. Indicative Financial Valuation (BA)',
      id: activeFinancialResult?.prediction_id ?? 'Not executed in session',
      detail: activeFinancialResult?.indicative_amount
        ? `${activeFinancialResult.indicative_amount.amount} ${activeFinancialResult.indicative_amount.currency} (${activeFinancialResult.origin})`
        : activeFinancialResult
          ? `status: ${activeFinancialResult.status}`
          : '—',
      standing: activeFinancialResult?.qualification ?? '—',
    },
    {
      stage: '7. Native Optimization (OR)',
      id: activeOptimizationResult?.result_id ?? 'Not executed in session',
      detail: activeOptimizationResult
        ? `solver: ${activeOptimizationResult.solver_status ?? '—'} · objective: ${String(activeOptimizationResult.objective_value ?? '—')}`
        : '—',
      standing: activeOptimizationResult?.decision_standing ?? '—',
    },
    {
      stage: '8. Integrated Decision (CEI)',
      id: activeCeiDecision?.result_id ?? 'Not executed in session',
      detail: activeCeiDecision ? `evidence_digest: ${activeCeiDecision.evidence_digest}` : '—',
      standing: activeCeiDecision?.status ?? '—',
    },
    {
      stage: '9. Separate Human Operational Review',
      id: lastOperationalReview?.review_id ?? 'Not executed in session',
      detail: lastOperationalReview
        ? `workflow_id: ${lastOperationalReview.workflow_id} · decision: ${lastOperationalReview.decision}`
        : '—',
      standing: lastOperationalReview?.decision ?? '—',
    },
  ];

  return (
    <div className="space-y-5 tm-enter" data-testid="live-reports-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('nav.reports')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={isAr ? 'اتصال حي · أدلة فعلية' : 'Saved results'} />
              {activeFactory && <StatusBadge tone="neutral" label={activeFactory.name} />}
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'نتائج الجلسة' : 'Session results'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'راجع نتائج الجلسة. التصدير وقياس الوفورات الفعلية غير متاحين هنا.'
                : 'Review results from this session. Exports and measured financial savings are unavailable here.'}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {(['PDF', 'Excel', 'CSV'] as const).map((fmt) => (
              <Button key={fmt} variant="secondary" size="sm" disabled title={`${fmt} export unavailable in academic BE-WP03-A profile`}>
                <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{fmt} (Unavailable)</span>
              </Button>
            ))}
          </div>
        </div>
      </MediaPosterSlot>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Live Provenance &amp; Evidence Chain</CardTitle>
            <CardDescription>
              Org: {activeOrgId || '—'} · Factory: {activeFactory?.factory_id ?? '—'} · Qualification: synthetic_only
            </CardDescription>
          </div>
          <TaqaMindLogo />
        </CardHeader>
        <CardContent>
          <TableContainer ariaLabel="Live evidence summary table">
            <Table>
              <TableHead>
                <tr>
                  <TableHeaderCell>Stage</TableHeaderCell>
                  <TableHeaderCell>Committed Resource ID</TableHeaderCell>
                  <TableHeaderCell>Verified Output / Digest</TableHeaderCell>
                  <TableHeaderCell>Standing</TableHeaderCell>
                </tr>
              </TableHead>
              <TableBody>
                {evidenceRows.map((row) => (
                  <TableRow key={row.stage}>
                    <TableCell className="font-semibold">{row.stage}</TableCell>
                    <TableCell><BidiValue mono className="text-[11px]">{row.id}</BidiValue></TableCell>
                    <TableCell><BidiValue mono className="text-[11px]">{row.detail}</BidiValue></TableCell>
                    <TableCell><StatusBadge tone="info" label={row.standing} /></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </CardContent>
      </Card>

      {/* Explicitly Unavailable Academic Boundaries */}
      <Card>
        <CardHeader>
          <CardTitle>Explicitly Unavailable Capabilities (Academic BE-WP03-A Boundary)</CardTitle>
        </CardHeader>
        <CardContent className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4 text-xs">
          {[
            'PDF / Excel / CSV Export',
            'Observed / Realized Financial Reporting',
            'Standalone Monitoring & Drift Dashboards',
            'Self-Service Price / Scenario Authority Creation',
          ].map((cap) => (
            <div
              key={cap}
              className="flex items-center justify-between gap-2 rounded-[var(--radius-btn)] border p-3"
              style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
            >
              <span>{cap}</span>
              <StatusBadge tone="warning" label="Unavailable" />
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}

export function ReportsPage() {
  return <WorkspaceMode live={LiveReportsWorkspace} demo={DemoReportsWorkspace} />;
}
