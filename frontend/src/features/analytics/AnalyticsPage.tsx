import { lazy } from 'react';
import { WorkspaceMode } from '@/app/RouteWrapper';
import { AlertTriangle, ArrowRight, CheckCircle2, DollarSign, Play, ShieldAlert } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { TaqaMindApiError, createIdempotencyKey, findResultByKind, taqamindApi } from '@/api/client';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { BidiValue, Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/DataDisplay';
import { Button } from '@/components/ui/FormControls';
import { MediaPosterSlot } from '@/components/ui/Media';
import { StatusBadge } from '@/components/ui/StatusBadge';

const DemoAnalyticsWorkspace = lazy(() => import('./DemoAnalyticsWorkspace'));

function LiveAnalyticsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const navigate = useNavigate();
  const {
    session,
    activeOrgId,
    activeFactoryId,
    activeFactory,
    activeTaskId,
    activePrediction,
    activePriceId,
    setActivePriceId,
    activeFinancialResult,
    setActiveFinancialResult,
    upsertTrackedJob,
    handleUnauthorized,
    journeyRefs,
    updateJourneyRefs,
  } = useLiveApi();

  const isAr = locale === 'ar';
  const [predictionIdInput, setPredictionIdInput] = useState(
    () => activePrediction?.prediction_id || journeyRefs.predictionId || '',
  );
  const [priceIdInput, setPriceIdInput] = useState(() => activePriceId || journeyRefs.priceId || '');
  const [finLookupId, setFinLookupId] = useState('');
  const [busy, setBusy] = useState(false);
  const [jobState, setJobState] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    if (activePrediction?.prediction_id && !predictionIdInput) {
      setPredictionIdInput(activePrediction.prediction_id);
    }
  }, [activePrediction, predictionIdInput]);

  useEffect(() => {
    if (activePriceId && !priceIdInput) {
      setPriceIdInput(activePriceId);
    }
  }, [activePriceId, priceIdInput]);

  const handleRunValuation = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !predictionIdInput.trim() || !priceIdInput.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    setJobState('queued');
    setActivePriceId(priceIdInput.trim());
    updateJourneyRefs({
      predictionId: predictionIdInput.trim(),
      priceId: priceIdInput.trim(),
    });
    try {
      const submitted = await taqamindApi.submitJob(
        activeOrgId,
        activeFactoryId,
        {
          kind: 'valuation',
          task_id: activeTaskId,
          prediction_id: predictionIdInput.trim(),
          price_id: priceIdInput.trim(),
        },
        session.csrf_token,
        createIdempotencyKey('valuation'),
        handleUnauthorized,
      );
      upsertTrackedJob(submitted, { kind: 'valuation', task_id: activeTaskId });
      setJobState(submitted.state);

      const finalJob = await taqamindApi.pollJobUntilTerminal(
        activeOrgId,
        activeFactoryId,
        submitted.job_id,
        (j) => {
          upsertTrackedJob(j, { kind: 'valuation', task_id: activeTaskId });
          setJobState(j.state);
        },
        handleUnauthorized,
      );

      if (finalJob.state === 'succeeded') {
        const link = findResultByKind(finalJob.results, 'indicative_financial_outcome');
        const finId = link?.result_id ?? finalJob.result_id;
        if (!finId) {
          setErrorMsg(`Valuation job ${finalJob.job_id} succeeded without indicative_financial_outcome link.`);
          return;
        }
        const res = await taqamindApi.getFinancialResult(activeOrgId, activeFactoryId, finId, handleUnauthorized);
        setActiveFinancialResult(res);
        const amtText = res.indicative_amount
          ? `${res.indicative_amount.amount} ${res.indicative_amount.currency}`
          : 'null';
        setStatusMsg(
          `Indicative valuation (${res.prediction_id}) completed: ${amtText} (origin: ${res.origin}, qualification: ${res.qualification}).`,
        );
      } else {
        setErrorMsg(`Valuation job ${finalJob.job_id} ended in state: ${finalJob.state}.`);
      }
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`Valuation failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setErrorMsg('Valuation request failed.');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleLoadFinancial = async (resultId: string) => {
    if (!session || !activeOrgId || !activeFactoryId || !resultId.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await taqamindApi.getFinancialResult(activeOrgId, activeFactoryId, resultId.trim(), handleUnauthorized);
      setActiveFinancialResult(res);
      const amtText = res.indicative_amount
        ? `${res.indicative_amount.amount} ${res.indicative_amount.currency}`
        : 'null';
      setStatusMsg(
        `Retrieved persisted financial result ${resultId.trim()}: ${amtText} (origin: ${res.origin}, qualification: ${res.qualification}).`,
      );
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`Load financial result failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setErrorMsg('Failed to load financial result.');
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5 tm-enter" data-testid="live-ba-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('nav.analytics')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'اتصال حي · مخبز محلي' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Live API · Local Bakery' : 'Live API · Synthetic')} />
              <StatusBadge tone="warning" label={isAr ? 'تقييم استرشادي فقط' : 'Indicative Valuation Only'} />
              {activeFactory && <StatusBadge tone="neutral" label={activeFactory.name} />}
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'التحليلات الاقتصادية والتقييم (اتصال حي)' : 'Business Analytics'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'حساب التقييم الاسترشادي العشري الدقيق باستخدام معرّف السعر الاصطناعي المصرح به — لا يمثل وفورات فعلية مرصودة.'
                : 'Live indicative Decimal financial valuation using a pre-provisioned authorized synthetic price ID. Never conflated with observed or realized savings.'}
            </p>
          </div>
          {activeFinancialResult && (
            <Button variant="primary" size="sm" onClick={() => void navigate('/workspace/optimization')} data-testid="live-proceed-to-or-btn">
              <span>{isAr ? 'الانتقال لبحوث العمليات' : 'Continue to Optimization'}</span>
              <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
            </Button>
          )}
        </div>
      </MediaPosterSlot>

      {errorMsg && (
        <div
          role="alert"
          data-testid="live-ba-error"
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
          data-testid="live-ba-status"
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
              <CardTitle>Submit Live Valuation Job</CardTitle>
              <CardDescription>POST /jobs (kind: &quot;valuation&quot;) → GET /financial-results/&#123;id&#125;</CardDescription>
            </div>
            <DollarSign className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="space-y-1">
              <label htmlFor="ba-pred-id" className="font-medium">Committed Prediction ID</label>
              <input
                id="ba-pred-id"
                data-testid="live-ba-prediction-id"
                value={predictionIdInput}
                onChange={(e) => setPredictionIdInput(e.target.value)}
                placeholder="prediction_id from ML Studio"
                className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
              />
            </div>

            <div className="space-y-1">
              <label htmlFor="ba-price-id" className="font-medium">
                Authorized Synthetic Price ID (pre-provisioned)
              </label>
              <input
                id="ba-price-id"
                data-testid="live-ba-price-id"
                value={priceIdInput}
                onChange={(e) => setPriceIdInput(e.target.value)}
                placeholder="UUID of authorized synthetic price authority"
                className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
              />
              <p className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                Price authority creation is unavailable in the self-service UI; use a pre-provisioned authorized synthetic price ID.
              </p>
            </div>

            <Button
              variant="primary"
              size="md"
              className="w-full"
              disabled={!session || !predictionIdInput.trim() || !priceIdInput.trim() || busy}
              onClick={() => void handleRunValuation()}
              data-testid="live-ba-submit-btn"
            >
              <Play className="h-4 w-4" aria-hidden="true" />
              <span>{busy ? `Running (${jobState ?? 'queued'})...` : 'Run Indicative Valuation'}</span>
            </Button>

            <div className="border-t pt-3 space-y-2" style={{ borderColor: 'var(--border)' }}>
              <div className="font-medium">Or retrieve persisted financial result:</div>
              <div className="flex gap-2">
                <input
                  aria-label="Financial result ID"
                  data-testid="live-ba-lookup-input"
                  value={finLookupId}
                  onChange={(e) => setFinLookupId(e.target.value)}
                  placeholder="indicative_financial_outcome result_id"
                  className="h-9 flex-1 rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!session || !finLookupId.trim() || busy}
                  onClick={() => void handleLoadFinancial(finLookupId)}
                  data-testid="live-ba-lookup-btn"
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
              <CardTitle>Indicative Financial Outcome (Exact Decimal)</CardTitle>
              <CardDescription>Preserves backend exact decimal string &amp; currency without rounding.</CardDescription>
            </div>
            <StatusBadge tone="warning" label="Observed Financial Savings: Unavailable" />
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            {activeFinancialResult ? (
              <div data-testid="live-ba-result" className="space-y-4">
                <div
                  className="rounded-[var(--radius-card)] border p-4 flex flex-wrap items-center justify-between gap-4"
                  style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}
                >
                  <div>
                    <div className="text-[11px] uppercase tracking-wider" style={{ color: 'var(--text-secondary)' }}>
                      Indicative Amount (Exact Decimal)
                    </div>
                    <div className="mt-1 text-2xl sm:text-3xl font-bold" style={{ color: 'var(--text-primary)' }}>
                      <BidiValue mono data-testid="live-ba-exact-amount">
                        {activeFinancialResult.indicative_amount
                          ? `${activeFinancialResult.indicative_amount.amount} ${activeFinancialResult.indicative_amount.currency}`
                          : 'null (unavailable)'}
                      </BidiValue>
                    </div>
                  </div>
                  <div className="flex flex-col items-end gap-1.5">
                    <StatusBadge tone="warning" label={`origin: ${activeFinancialResult.origin}`} />
                    <StatusBadge tone="info" label={`qualification: ${activeFinancialResult.qualification}`} />
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  <div>prediction_id: {activeFinancialResult.prediction_id}</div>
                  <div>status: {activeFinancialResult.status}</div>
                  <div>storage_mode: {activeFinancialResult.mode} (adapter only)</div>
                  <div>observed_savings: UNAVAILABLE (indicative only)</div>
                </div>
              </div>
            ) : (
              <p style={{ color: 'var(--text-secondary)' }}>
                Enter a committed <BidiValue mono>prediction_id</BidiValue> and pre-provisioned synthetic <BidiValue mono>price_id</BidiValue> to run live valuation.
              </p>
            )}

            <div
              className="rounded-[var(--radius-btn)] border p-3 text-[11px] flex items-start gap-2"
              style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-secondary)' }}
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />
              <span>
                Indicative academic valuation only — does NOT represent observed accounting profit or realized industrial savings. Observed financial reporting remains explicitly unavailable.
              </span>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function AnalyticsPage() {
  return <WorkspaceMode live={LiveAnalyticsWorkspace} demo={DemoAnalyticsWorkspace} />;
}
