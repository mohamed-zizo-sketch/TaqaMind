import { lazy } from 'react';
import { WorkspaceMode } from '@/app/RouteWrapper';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  GitBranch,
  Play,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import {
  TaqaMindApiError,
  createIdempotencyKey,
  findResultByKind,
  taqamindApi,
  type LiveOptimizationResult,
} from '@/api/client';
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
import { Select } from '@/components/ui/Select';
import { StatusBadge } from '@/components/ui/StatusBadge';

const DemoOptimizationWorkspace = lazy(() => import('./DemoOptimizationWorkspace'));

interface LiveOrRunRecord {
  readonly label: string;
  readonly scenario_id: string;
  readonly result: LiveOptimizationResult;
}

function LiveOptimizationWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const navigate = useNavigate();
  const {
    session,
    activeOrgId,
    activeFactoryId,
    activeFactory,
    activeTaskId,
    activeScenarioId,
    setActiveScenarioId,
    activeOptimizationResult,
    setActiveOptimizationResult,
    upsertTrackedJob,
    handleUnauthorized,
    journeyRefs,
    updateJourneyRefs,
  } = useLiveApi();

  const isAr = locale === 'ar';
  const [scenarioIdInput, setScenarioIdInput] = useState(
    () => activeScenarioId || journeyRefs.allocationScenarioId || '',
  );
  const [solverFamily, setSolverFamily] = useState<'allocation' | 'scheduling'>('allocation');
  const [optLookupId, setOptLookupId] = useState('');
  const [runHistory, setRunHistory] = useState<readonly LiveOrRunRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [jobState, setJobState] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    if (activeScenarioId && !scenarioIdInput) setScenarioIdInput(activeScenarioId);
  }, [activeScenarioId, scenarioIdInput]);

  const handleRunOptimization = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !scenarioIdInput.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    setJobState('queued');
    const cleanScenario = scenarioIdInput.trim();
    setActiveScenarioId(cleanScenario);
    updateJourneyRefs(
      solverFamily === 'allocation'
        ? { allocationScenarioId: cleanScenario }
        : { schedulingScenarioId: cleanScenario },
    );

    try {
      const submitted = await taqamindApi.submitJob(
        activeOrgId,
        activeFactoryId,
        {
          kind: 'optimization',
          task_id: activeTaskId,
          scenario_id: cleanScenario,
        },
        session.csrf_token,
        createIdempotencyKey('opt'),
        handleUnauthorized,
      );
      upsertTrackedJob(submitted, { kind: 'optimization', task_id: activeTaskId });
      setJobState(submitted.state);

      const finalJob = await taqamindApi.pollJobUntilTerminal(
        activeOrgId,
        activeFactoryId,
        submitted.job_id,
        (j) => {
          upsertTrackedJob(j, { kind: 'optimization', task_id: activeTaskId });
          setJobState(j.state);
        },
        handleUnauthorized,
      );

      if (finalJob.state === 'succeeded') {
        const link = findResultByKind(finalJob.results, 'optimization_result');
        const optId = link?.result_id ?? finalJob.result_id;
        if (!optId) {
          setErrorMsg(`Optimization job ${finalJob.job_id} succeeded without optimization_result link.`);
          return;
        }
        const res = await taqamindApi.getOptimizationResult(activeOrgId, activeFactoryId, optId, handleUnauthorized);
        setActiveOptimizationResult(res);
        setRunHistory((prev) => [
          {
            label: solverFamily === 'allocation' ? 'HiGHS Allocation (FB-OR01)' : 'CP-SAT Scheduling (FB-OR02)',
            scenario_id: cleanScenario,
            result: res,
          },
          ...prev,
        ]);
        setStatusMsg(
          `Optimization ${res.result_id} completed — solver_status: ${res.solver_status ?? 'unknown'}, standing: ${res.decision_standing}, objective: ${String(res.objective_value ?? '—')}.`,
        );
      } else {
        setErrorMsg(`Optimization job ${finalJob.job_id} ended in state: ${finalJob.state}.`);
      }
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`Optimization failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setErrorMsg('Optimization execution failed.');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleLoadOptimization = async (resultId: string) => {
    if (!session || !activeOrgId || !activeFactoryId || !resultId.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await taqamindApi.getOptimizationResult(activeOrgId, activeFactoryId, resultId.trim(), handleUnauthorized);
      setActiveOptimizationResult(res);
      setStatusMsg(
        `Retrieved persisted optimization ${res.result_id} — solver_status: ${res.solver_status ?? 'unknown'}, standing: ${res.decision_standing}, objective: ${String(res.objective_value ?? '—')}.`,
      );
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`Load optimization failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setErrorMsg('Failed to retrieve optimization result.');
      }
    } finally {
      setBusy(false);
    }
  };

  const solverBadgeTone = (status: string | null | undefined) => {
    const norm = (status ?? '').toLowerCase();
    if (norm === 'optimal' || norm === 'feasible') return 'success' as const;
    if (norm.includes('infeasible') || norm.includes('fail') || norm.includes('error')) return 'error' as const;
    return 'warning' as const;
  };

  return (
    <div className="space-y-5 tm-enter" data-testid="live-or-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('nav.optimization')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'اتصال حي · مخبز محلي' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Live API · Local Bakery' : 'Live API · Synthetic')} />
              <StatusBadge tone="neutral" label="HiGHS Allocation & CP-SAT Scheduling" />
              {activeFactory && <StatusBadge tone="neutral" label={activeFactory.name} />}
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'استوديو بحوث العمليات والتحسين (اتصال حي)' : 'Optimization Studio'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'تشغيل محركات HiGHS للتخصيص وCP-SAT للجدولة مع عرض حالة الحل والبصمات الرقمية وإلزامية المراجعة البشرية.'
                : 'Submit qualified native optimization jobs (HiGHS Allocation & CP-SAT Scheduling) using pre-provisioned authorized synthetic scenarios. Mandatory human review — zero automatic actuation.'}
            </p>
          </div>
          {activeOptimizationResult && (
            <Button variant="primary" size="sm" onClick={() => void navigate('/workspace/decisions')} data-testid="live-proceed-to-cei-btn">
              <span>{isAr ? 'الانتقال لمركز القرارات المتكاملة' : 'Continue to Integrated Decisions (CEI)'}</span>
              <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
            </Button>
          )}
        </div>
      </MediaPosterSlot>

      {errorMsg && (
        <div
          role="alert"
          data-testid="live-or-error"
          className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-3 text-xs"
          style={{ backgroundColor: 'var(--status-error-bg)', borderColor: 'var(--status-error-border)', color: 'var(--status-error)' }}
        >
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorMsg}</span>
        </div>
      )}

      {statusMsg && (
        <div
          role="status"
          data-testid="live-or-status"
          className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-3 text-xs"
          style={{ backgroundColor: 'var(--status-info-bg)', borderColor: 'var(--status-info-border)', color: 'var(--text-primary)' }}
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-info)' }} aria-hidden="true" />
          <span>{statusMsg}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <Card className="xl:col-span-5">
          <CardHeader>
            <div>
              <CardTitle>Submit Native Optimization Job</CardTitle>
              <CardDescription>POST /jobs (kind: &quot;optimization&quot;) → GET /optimization-results/&#123;id&#125;</CardDescription>
            </div>
            <GitBranch className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="space-y-1">
              <span className="font-medium">Solver Family Label</span>
              <Select
                value={solverFamily}
                onValueChange={(v) => setSolverFamily(v as 'allocation' | 'scheduling')}
                ariaLabel="Solver family"
                className="w-full"
                options={[
                  { value: 'allocation', label: 'HiGHS Allocation (FB-OR01)' },
                  { value: 'scheduling', label: 'CP-SAT Scheduling (FB-OR02)' },
                ]}
              />
            </div>

            <div className="space-y-1">
              <label htmlFor="or-scenario-id" className="font-medium">
                Authorized Synthetic Scenario ID (pre-provisioned)
              </label>
              <input
                id="or-scenario-id"
                data-testid="live-or-scenario-id"
                value={scenarioIdInput}
                onChange={(e) => setScenarioIdInput(e.target.value)}
                placeholder="UUID of pre-provisioned synthetic OR scenario"
                className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
              />
              <p className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                Scenario authority creation is unavailable in self-service UI; enter an authorized pre-provisioned synthetic scenario ID.
              </p>
            </div>

            <Button
              variant="primary"
              size="md"
              className="w-full"
              disabled={!session || !scenarioIdInput.trim() || busy}
              onClick={() => void handleRunOptimization()}
              data-testid="live-or-submit-btn"
            >
              <Play className="h-4 w-4" aria-hidden="true" />
              <span>{busy ? `Solving (${jobState ?? 'queued'})...` : 'Run Native Optimization'}</span>
            </Button>

            <div className="border-t pt-3 space-y-2" style={{ borderColor: 'var(--border)' }}>
              <div className="font-medium">Or retrieve persisted optimization result:</div>
              <div className="flex gap-2">
                <input
                  aria-label="Optimization result ID"
                  data-testid="live-or-lookup-input"
                  value={optLookupId}
                  onChange={(e) => setOptLookupId(e.target.value)}
                  placeholder="optimization_result result_id"
                  className="h-9 flex-1 rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!session || !optLookupId.trim() || busy}
                  onClick={() => void handleLoadOptimization(optLookupId)}
                  data-testid="live-or-lookup-btn"
                >
                  Retrieve
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="xl:col-span-7">
          <CardHeader>
            <div>
              <CardTitle>Optimization Result &amp; Attestation</CardTitle>
              <CardDescription>Solver feasibility, objective value, cryptographic digests &amp; human-review gate.</CardDescription>
            </div>
            <ShieldCheck className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            {activeOptimizationResult ? (
              <div data-testid="live-or-result" className="space-y-3">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  {[
                    { k: 'Solver Status', v: activeOptimizationResult.solver_status ?? '—' },
                    { k: 'Standing', v: activeOptimizationResult.decision_standing },
                    { k: 'Objective', v: String(activeOptimizationResult.objective_value ?? '—') },
                    { k: 'Human Review', v: activeOptimizationResult.approval_required ? 'MANDATORY' : 'Required' },
                  ].map((item) => (
                    <div
                      key={item.k}
                      className="rounded-[var(--radius-btn)] border p-2.5"
                      style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                    >
                      <div className="text-[10.5px]" style={{ color: 'var(--text-secondary)' }}>{item.k}</div>
                      <div className="mt-1 font-mono font-bold text-xs">{item.v}</div>
                    </div>
                  ))}
                </div>

                <div
                  className="rounded-[var(--radius-btn)] border p-3 font-mono text-[11px] space-y-1 break-all"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-secondary)' }}
                >
                  <div>result_id: {activeOptimizationResult.result_id}</div>
                  <div>formulation: {activeOptimizationResult.formulation_id ?? '—'} · termination: {activeOptimizationResult.native_termination.join(', ') || '—'} · storage_mode: {activeOptimizationResult.mode} (adapter only)</div>
                  <div>operation_digest: {activeOptimizationResult.operation_digest}</div>
                  <div>attestation_digest: {activeOptimizationResult.attestation_digest ?? '—'}</div>
                </div>
              </div>
            ) : (
              <p style={{ color: 'var(--text-secondary)' }}>
                Submit an authorized HiGHS Allocation or CP-SAT Scheduling scenario ID to inspect live solver results.
              </p>
            )}

            {runHistory.length > 0 && (
              <div className="space-y-2">
                <div className="font-semibold">Session Optimization Runs ({runHistory.length})</div>
                <TableContainer ariaLabel="Live optimization runs table">
                  <Table>
                    <TableHead>
                      <tr>
                        <TableHeaderCell>Solver Family</TableHeaderCell>
                        <TableHeaderCell>Scenario ID</TableHeaderCell>
                        <TableHeaderCell>Status</TableHeaderCell>
                        <TableHeaderCell>Objective</TableHeaderCell>
                      </tr>
                    </TableHead>
                    <TableBody>
                      {runHistory.map((run) => (
                        <TableRow key={run.result.result_id}>
                          <TableCell>{run.label}</TableCell>
                          <TableCell><BidiValue mono className="text-[11px]">{run.scenario_id}</BidiValue></TableCell>
                          <TableCell><StatusBadge tone={solverBadgeTone(run.result.solver_status)} label={run.result.solver_status ?? run.result.decision_standing} /></TableCell>
                          <TableCell><BidiValue mono>{String(run.result.objective_value ?? '—')}</BidiValue></TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              </div>
            )}

            <div
              className="rounded-[var(--radius-btn)] border p-3 text-[11px] flex items-start gap-2"
              style={{ backgroundColor: 'var(--status-warning-bg)', borderColor: 'var(--status-warning-border)', color: 'var(--text-primary)' }}
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />
              <span>
                approval_required: true — Optimization recommendations are advisory and require explicit human decision review. Zero PLC/SCADA actuation.
              </span>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function OptimizationPage() {
  return <WorkspaceMode live={LiveOptimizationWorkspace} demo={DemoOptimizationWorkspace} />;
}
