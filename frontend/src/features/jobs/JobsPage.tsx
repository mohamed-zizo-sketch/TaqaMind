import { lazy } from 'react';
import { WorkspaceMode } from '@/app/RouteWrapper';
import { RefreshCw, ShieldAlert, XCircle } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { TaqaMindApiError, createIdempotencyKey, taqamindApi } from '@/api/client';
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

const DemoJobsWorkspace = lazy(() => import('./DemoJobsWorkspace'));

function LiveJobsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const {
    session,
    activeOrgId,
    activeFactoryId,
    activeFactory,
    trackedJobs,
    upsertTrackedJob,
    handleUnauthorized,
  } = useLiveApi();

  const isAr = locale === 'ar';
  const [lookupId, setLookupId] = useState('');
  const [busyJobId, setBusyJobId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const badgeTone = (state: string) => {
    if (state === 'succeeded') return 'success' as const;
    if (state === 'running') return 'info' as const;
    if (state === 'queued') return 'warning' as const;
    return 'error' as const;
  };

  const handleRefreshJob = async (jobId: string) => {
    if (!session || !activeOrgId || !activeFactoryId || !jobId.trim()) return;
    setBusyJobId(jobId);
    setErrorMsg(null);
    try {
      const latest = await taqamindApi.getJob(activeOrgId, activeFactoryId, jobId.trim(), handleUnauthorized);
      upsertTrackedJob(latest);
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`GET /jobs/${jobId} failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      }
    } finally {
      setBusyJobId(null);
    }
  };

  const handleCancelJob = async (jobId: string) => {
    if (!session || !activeOrgId || !activeFactoryId) return;
    setBusyJobId(jobId);
    setErrorMsg(null);
    try {
      const updated = await taqamindApi.cancelJob(
        activeOrgId,
        activeFactoryId,
        jobId,
        session.csrf_token,
        createIdempotencyKey('cancel-job'),
        handleUnauthorized,
      );
      upsertTrackedJob(updated);
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`Cancel job failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      }
    } finally {
      setBusyJobId(null);
    }
  };

  const routeForResultKind = (kind: string) => {
    if (kind === 'readiness_assessment') return '/workspace/datasets';
    if (kind === 'model_version' || kind === 'prediction_execution') return '/workspace/ml';
    if (kind === 'indicative_financial_outcome') return '/workspace/analytics';
    if (kind === 'optimization_result') return '/workspace/optimization';
    if (kind === 'integrated_decision_evidence') return '/workspace/decisions';
    return '/workspace/reports';
  };

  return (
    <div className="space-y-5 tm-enter" data-testid="live-jobs-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('nav.jobs')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'مساحة المخبز' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Bakery workspace' : 'Live API · Synthetic')} />
              {activeFactory && <StatusBadge tone="neutral" label={activeFactory.name} />}
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'متابعة المهام' : 'Jobs & Activity'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'تابع المهام اللي بدأتها في الجلسة دي. اضغط تحديث لمعرفة آخر حالة.'
                : 'Follow the tasks started in this session. Choose Refresh to check a task again.'}
            </p>
          </div>
          <StatusBadge tone="neutral" label={`${trackedJobs.length} Session Jobs`} />
        </div>
      </MediaPosterSlot>

      {errorMsg && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-3 text-xs"
          style={{ backgroundColor: 'var(--status-error-bg)', borderColor: 'var(--status-error-border)', color: 'var(--status-error)' }}
        >
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorMsg}</span>
        </div>
      )}

      <details><summary className="cursor-pointer mb-2">{isAr?'بحث برقم مهمة سابقة':'Find a previous task by reference'}</summary>
      <Card>
        <CardContent className="pt-4 pb-4 flex flex-wrap items-center gap-2.5 text-xs">
          <input
            aria-label="Lookup job ID"
            data-testid="live-job-lookup-input"
            value={lookupId}
            onChange={(e) => setLookupId(e.target.value)}
            placeholder={isAr?'الصق رقم المهمة':'Paste task reference'}
            className="h-9 flex-1 min-w-[220px] rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
            style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
          />
          <Button
            variant="secondary"
            size="sm"
            disabled={!session || !lookupId.trim() || busyJobId !== null}
            onClick={() => void handleRefreshJob(lookupId)}
            data-testid="live-job-lookup-btn"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{isAr?'بحث':'Find task'}</span>
          </Button>
        </CardContent>
      </Card></details>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>{isAr?'مهام الجلسة':'Session tasks'} ({trackedJobs.length})</CardTitle>
            <CardDescription>
              Note: Succeeded integrated_decision jobs have result_id: null and carry 4 typed entries inside results[].
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          {trackedJobs.length === 0 ? (
            <p className="py-4 text-xs" style={{ color: 'var(--text-secondary)' }}>
              {isAr?'مفيش مهام في الجلسة دي لحد دلوقتي. ابدأ بفحص بيانات التدريب أو توقع الفاقد.':'No tasks yet in this session. Start a data check or a waste forecast.'}
            </p>
          ) : (
            <TableContainer ariaLabel="Live jobs table">
              <Table>
                <TableHead>
                  <tr>
                    <TableHeaderCell>{isAr?'رقم المهمة':'Reference'}</TableHeaderCell>
                    <TableHeaderCell>{isAr?'المهمة':'Task'}</TableHeaderCell>
                    <TableHeaderCell>{isAr?'الحالة':'Status'}</TableHeaderCell>
                    <TableHeaderCell>{isAr?'النتائج':'Results'}</TableHeaderCell>
                    <TableHeaderCell>{isAr?'إجراءات':'Actions'}</TableHeaderCell>
                  </tr>
                </TableHead>
                <TableBody>
                  {trackedJobs.map((job) => {
                    const cancellable = job.state === 'queued' || job.state === 'running';
                    return (
                      <TableRow key={job.job_id} data-testid={`live-job-row-${job.job_id}`}>
                        <TableCell><BidiValue mono className="text-[11px]">{job.job_id}</BidiValue></TableCell>
                        <TableCell>
                          <div className="font-mono text-xs font-semibold">{({training:isAr?'تدريب النموذج':'Model training',prediction:isAr?'توقع الفاقد':'Waste forecast',dataset_readiness:isAr?'فحص البيانات':'Data check'} as Record<string,string>)[job.kind]??job.kind}</div>
                          <div className="font-mono text-[10.5px]" style={{ color: 'var(--text-secondary)' }}>{job.task_id}</div>
                        </TableCell>
                        <TableCell>
                          <StatusBadge tone={badgeTone(job.state)} label={isAr?({queued:'في الانتظار',running:'قيد التنفيذ',succeeded:'اكتملت',failed:'تعذرت',cancelled:'أُلغيت'} as Record<string,string>)[job.state]??job.state:job.state} />
                        </TableCell>
                        <TableCell>
                          <div className="space-y-1 text-[11px] font-mono">
                            {job.results.length===0&&<div>{job.result_id??'—'}</div>}
                            {job.results.map((r) => (
                              <div key={`${r.result_kind}-${r.result_id}`}>
                                <Link
                                  to={routeForResultKind(r.result_kind)}
                                  className="underline hover:opacity-80"
                                  style={{ color: 'var(--brand-text)' }}
                                >
                                  {r.result_kind}: {r.result_id.slice(0, 12)}…
                                </Link>
                              </div>
                            ))}
                          </div>
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-wrap gap-1.5">
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={!session || busyJobId === job.job_id}
                              onClick={() => void handleRefreshJob(job.job_id)}
                            >
                              <RefreshCw className="h-3 w-3" aria-hidden="true" />
                              <span>{isAr?'تحديث':'Refresh'}</span>
                            </Button>
                            {cancellable && (
                              <Button
                                variant="secondary"
                                size="sm"
                                disabled={!session || busyJobId === job.job_id}
                                onClick={() => void handleCancelJob(job.job_id)}
                                data-testid={`cancel-job-${job.job_id}`}
                              >
                                <XCircle className="h-3 w-3" aria-hidden="true" />
                                <span>{isAr?'إلغاء':'Cancel'}</span>
                              </Button>
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export function JobsPage() {
  return <WorkspaceMode live={LiveJobsWorkspace} demo={DemoJobsWorkspace} />;
}
