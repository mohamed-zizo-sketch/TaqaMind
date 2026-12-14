import { lazy } from 'react';
import { WorkspaceMode } from '@/app/RouteWrapper';
import { CheckCircle2, Play, Scale, ShieldAlert, ShieldCheck, XCircle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { TaqaMindApiError, createIdempotencyKey, findResultByKind, taqamindApi } from '@/api/client';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi, type CeiCommittedLinks } from '@/app/providers/LiveApiProvider';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/DataDisplay';
import { Button } from '@/components/ui/FormControls';
import { MediaPosterSlot } from '@/components/ui/Media';
import { StatusBadge } from '@/components/ui/StatusBadge';

const DemoDecisionsWorkspace = lazy(() => import('./DemoDecisionsWorkspace'));

function LiveDecisionsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const {
    session,
    activeOrgId,
    activeFactoryId,
    activeFactory,
    activeTaskId,
    activePrediction,
    activePriceId,
    activeScenarioId,
    activeCeiLinks,
    setActiveCeiLinks,
    activeCeiDecision,
    setActiveCeiDecision,
    lastOperationalReview,
    setLastOperationalReview,
    upsertTrackedJob,
    handleUnauthorized,
    journeyRefs,
    updateJourneyRefs,
  } = useLiveApi();

  const isAr = locale === 'ar';

  const [predictionId, setPredictionId] = useState(
    () => activePrediction?.prediction_id || journeyRefs.predictionId || '',
  );
  const [scenarioId, setScenarioId] = useState(
    () => activeScenarioId || journeyRefs.allocationScenarioId || '',
  );
  const [priceId, setPriceId] = useState(() => activePriceId || journeyRefs.priceId || '');

  // Review inputs (pre-populated from authoritative GET /integrated-decisions/{id} or cross-user sessionStorage handoff)
  const [evidenceIdLookup, setEvidenceIdLookup] = useState(() => journeyRefs.ceiEvidenceId || '');
  const [workflowIdInput, setWorkflowIdInput] = useState(
    () => activeCeiDecision?.result_id || journeyRefs.ceiWorkflowId || '',
  );
  const [evidenceShaInput, setEvidenceShaInput] = useState(
    () => activeCeiDecision?.evidence_digest || journeyRefs.ceiEvidenceDigest || '',
  );
  const [reviewDecision, setReviewDecision] = useState<'approved' | 'rejected' | ''>('');
  const [rationale, setRationale] = useState('');

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [jobState, setJobState] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    if (activeCeiDecision) {
      setWorkflowIdInput(activeCeiDecision.result_id);
      if (activeCeiDecision.evidence_digest) {
        setEvidenceShaInput(activeCeiDecision.evidence_digest);
      }
    }
  }, [activeCeiDecision]);

  const handleLoadCeiEvidence = async (evidenceId: string) => {
    if (!session || !activeOrgId || !activeFactoryId || !evidenceId.trim()) return;
    setBusyAction('load-cei');
    setErrorMsg(null);
    try {
      const dec = await taqamindApi.getIntegratedDecision(
        activeOrgId,
        activeFactoryId,
        evidenceId.trim(),
        handleUnauthorized,
      );
      setActiveCeiDecision(dec);
      setWorkflowIdInput(dec.result_id);
      setEvidenceShaInput(dec.evidence_digest);
      updateJourneyRefs({
        ceiEvidenceId: evidenceId.trim(),
        ceiWorkflowId: dec.result_id,
        ceiEvidenceDigest: dec.evidence_digest,
      });
      setStatusMsg(
        `Loaded CEI evidence ${evidenceId.trim()} — authoritative workflow_id: ${dec.result_id}, status: ${dec.status}.`,
      );
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`Load CEI failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setErrorMsg('Failed to fetch integrated decision evidence.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunCei = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !predictionId.trim() || !scenarioId.trim() || !priceId.trim()) {
      return;
    }
    setBusyAction('cei');
    setErrorMsg(null);
    setStatusMsg(null);
    setJobState('queued');
    try {
      const submitted = await taqamindApi.submitJob(
        activeOrgId,
        activeFactoryId,
        {
          kind: 'integrated_decision',
          task_id: activeTaskId,
          prediction_id: predictionId.trim(),
          scenario_id: scenarioId.trim(),
          price_id: priceId.trim(),
        },
        session.csrf_token,
        createIdempotencyKey('cei'),
        handleUnauthorized,
      );
      upsertTrackedJob(submitted, { kind: 'integrated_decision', task_id: activeTaskId });
      setJobState(submitted.state);

      const finalJob = await taqamindApi.pollJobUntilTerminal(
        activeOrgId,
        activeFactoryId,
        submitted.job_id,
        (j) => {
          upsertTrackedJob(j, { kind: 'integrated_decision', task_id: activeTaskId });
          setJobState(j.state);
        },
        handleUnauthorized,
      );

      if (finalJob.state === 'succeeded') {
        // BE-WP03-A contract: succeeded integrated_decision has result_id === null and 4 typed entries in results[]
        const predLink = findResultByKind(finalJob.results, 'prediction_execution');
        const finLink = findResultByKind(finalJob.results, 'indicative_financial_outcome');
        const optLink = findResultByKind(finalJob.results, 'optimization_result');
        const ceiEvidenceLink = findResultByKind(finalJob.results, 'integrated_decision_evidence');

        const links: CeiCommittedLinks = {
          ...(predLink ? { prediction_execution: predLink } : {}),
          ...(finLink ? { indicative_financial_outcome: finLink } : {}),
          ...(optLink ? { optimization_result: optLink } : {}),
          ...(ceiEvidenceLink ? { integrated_decision_evidence: ceiEvidenceLink } : {}),
        };
        setActiveCeiLinks(links);

        if (!ceiEvidenceLink) {
          setErrorMsg(`CEI job ${finalJob.job_id} succeeded without integrated_decision_evidence entry in results[].`);
          return;
        }
        setEvidenceIdLookup(ceiEvidenceLink.result_id);
        const dec = await taqamindApi.getIntegratedDecision(
          activeOrgId,
          activeFactoryId,
          ceiEvidenceLink.result_id,
          handleUnauthorized,
        );
        setActiveCeiDecision(dec);
        setWorkflowIdInput(dec.result_id);
        setEvidenceShaInput(dec.evidence_digest);
        updateJourneyRefs({
          ceiEvidenceId: ceiEvidenceLink.result_id,
          ceiWorkflowId: dec.result_id,
          ceiEvidenceDigest: dec.evidence_digest,
        });
        setStatusMsg(
          `CEI job ${finalJob.job_id} committed 4 typed results (job.result_id is null as expected). Authoritative workflow_id: ${dec.result_id}. Separate authorized reviewer required for operational review.`,
        );
      } else {
        setErrorMsg(`CEI job ${finalJob.job_id} ended in state: ${finalJob.state}.`);
      }
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(`CEI execution failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setErrorMsg('CEI execution failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleSubmitReview = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !workflowIdInput.trim() || !evidenceShaInput.trim()) return;
    if (reviewDecision !== 'approved' && reviewDecision !== 'rejected') {
      setErrorMsg('Explicit human decision required: select either Approved or Rejected before submitting.');
      return;
    }
    if (!rationale.trim()) {
      setErrorMsg('Human rationale is required for operational review.');
      return;
    }

    setBusyAction('review');
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const review = await taqamindApi.recordOperationalReview(
        activeOrgId,
        activeFactoryId,
        workflowIdInput.trim(),
        {
          decision: reviewDecision,
          evidence_sha256: evidenceShaInput.trim(),
          rationale: rationale.trim(),
        },
        session.csrf_token,
        createIdempotencyKey('cei-review'),
        handleUnauthorized,
      );
      setLastOperationalReview(review);
      setStatusMsg(
        `Operational review recorded (review_id: ${review.review_id}, decision: ${review.decision}, workflow_id: ${review.workflow_id}).`,
      );
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setErrorMsg(
          `Operational review rejected — HTTP ${err.status} (${err.code}): ${err.detail}${
            err.status === 403
              ? ' — Note: Separation of duties requires a separate authorized reviewer (analyst self-review is rejected).'
              : ''
          }`,
        );
      } else {
        setErrorMsg('Operational review submission failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="space-y-5 tm-enter" data-testid="live-cei-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('nav.decisions')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'اتصال حي · مخبز محلي' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Live API · Local Bakery' : 'Live API · Synthetic')} />
              <StatusBadge tone="warning" label="Mandatory Separate Human Review · Non-Executing" />
              {activeFactory && <StatusBadge tone="neutral" label={activeFactory.name} />}
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'مركز القرارات المتكاملة (CEI — اتصال حي)' : 'Integrated Decision Center (CEI)'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'تشغيل القرار المتكامل وربط النتائج الأربع الملتزم بها وتنفيذ مراجعة بشرية منفصلة دون موافقة تلقائية.'
                : 'Submit integrated_decision, inspect all 4 typed committed results[] (job.result_id === null), and record explicit separate-human operational review.'}
            </p>
          </div>
          {lastOperationalReview && (
            <StatusBadge tone="success" label={`Review: ${lastOperationalReview.decision}`} />
          )}
        </div>
      </MediaPosterSlot>

      {errorMsg && (
        <div
          role="alert"
          data-testid="live-cei-error"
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
          data-testid="live-cei-status"
          className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-3 text-xs"
          style={{ backgroundColor: 'var(--status-info-bg)', borderColor: 'var(--status-info-border)', color: 'var(--text-primary)' }}
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-info)' }} aria-hidden="true" />
          <span>{statusMsg}</span>
        </div>
      )}

      {/* 4 Committed Results[] Dispatch Strip */}
      {activeCeiLinks && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4" data-testid="live-cei-4-results">
          {(
            [
              ['prediction_execution', '1. Prediction Execution'],
              ['indicative_financial_outcome', '2. Indicative Valuation'],
              ['optimization_result', '3. Optimization Result'],
              ['integrated_decision_evidence', '4. CEI Evidence Package'],
            ] as const
          ).map(([kind, title]) => {
            const link = activeCeiLinks[kind];
            return (
              <div
                key={kind}
                data-testid={`cei-link-${kind}`}
                className="rounded-[var(--radius-card)] border p-3.5 space-y-1"
                style={{
                  backgroundColor: kind === 'integrated_decision_evidence' ? 'var(--brand-tint)' : 'var(--surface)',
                  borderColor: kind === 'integrated_decision_evidence' ? 'var(--brand-border)' : 'var(--border)',
                }}
              >
                <div className="text-xs font-bold">{title}</div>
                <div className="font-mono text-[10.5px]" style={{ color: 'var(--text-secondary)' }}>
                  result_kind: {kind}
                </div>
                <div className="font-mono text-[11px] break-all" style={{ color: 'var(--text-primary)' }}>
                  {link?.result_id ?? '—'}
                </div>
                {link?.content_sha256 && (
                  <div className="font-mono text-[10px] break-all" style={{ color: 'var(--text-secondary)' }}>
                    sha256: {link.content_sha256.slice(0, 20)}…
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        {/* Left: Submit CEI Job */}
        <Card className="xl:col-span-5">
          <CardHeader>
            <div>
              <CardTitle>1. Submit Integrated Decision (CEI)</CardTitle>
              <CardDescription>POST /jobs (kind: &quot;integrated_decision&quot;) → dispatch 4 results[] by result_kind</CardDescription>
            </div>
            <Scale className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="space-y-1">
              <label htmlFor="cei-pred-id" className="font-medium">Prediction ID</label>
              <input
                id="cei-pred-id"
                data-testid="live-cei-prediction-id"
                value={predictionId}
                onChange={(e) => setPredictionId(e.target.value)}
                placeholder="prediction_id from ML Studio"
                className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="cei-scenario-id" className="font-medium">Optimization Scenario ID</label>
              <input
                id="cei-scenario-id"
                data-testid="live-cei-scenario-id"
                value={scenarioId}
                onChange={(e) => setScenarioId(e.target.value)}
                placeholder="Authorized synthetic scenario_id"
                className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="cei-price-id" className="font-medium">Authorized Synthetic Price ID</label>
              <input
                id="cei-price-id"
                data-testid="live-cei-price-id"
                value={priceId}
                onChange={(e) => setPriceId(e.target.value)}
                placeholder="Authorized synthetic price_id"
                className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
              />
            </div>
            <Button
              variant="primary"
              size="md"
              className="w-full"
              disabled={!session || !predictionId.trim() || !scenarioId.trim() || !priceId.trim() || busyAction !== null}
              onClick={() => void handleRunCei()}
              data-testid="live-cei-submit-btn"
            >
              <Play className="h-4 w-4" aria-hidden="true" />
              <span>{busyAction === 'cei' ? `Running CEI (${jobState ?? 'queued'})...` : 'Submit Integrated Decision Job'}</span>
            </Button>

            <div className="border-t pt-3 space-y-2" style={{ borderColor: 'var(--border)' }}>
              <div className="font-medium">Or load existing CEI evidence (for reviewer sign-in):</div>
              <div className="flex gap-2">
                <input
                  aria-label="CEI evidence ID"
                  data-testid="live-cei-load-evidence-input"
                  value={evidenceIdLookup}
                  onChange={(e) => setEvidenceIdLookup(e.target.value)}
                  placeholder="integrated_decision_evidence result_id"
                  className="h-9 flex-1 rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!session || !evidenceIdLookup.trim() || busyAction !== null}
                  onClick={() => void handleLoadCeiEvidence(evidenceIdLookup)}
                  data-testid="live-cei-load-evidence-btn"
                >
                  Load
                </Button>
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Right: Separate Authorized Human Operational Review */}
        <Card className="xl:col-span-7">
          <CardHeader>
            <div>
              <CardTitle>2. Separate Authorized Human Operational Review</CardTitle>
              <CardDescription>
                POST /integrated-decisions/&#123;workflow_id&#125;/review — analyst&apos;s own review is rejected; never auto-approved.
              </CardDescription>
            </div>
            <ShieldCheck className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            <div
              className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-btn)] border p-3"
              style={{ backgroundColor: 'var(--status-warning-bg)', borderColor: 'var(--status-warning-border)' }}
            >
              <span>
                Signed in as <strong>{session?.display_name ?? 'Unauthenticated'}</strong>. Separation of duties requires a different authorized reviewer than the analyst who created the CEI decision.
              </span>
              <Link
                to="/login?next=/workspace/decisions"
                data-testid="cei-switch-reviewer-link"
                className="font-semibold underline"
                style={{ color: 'var(--brand-text)' }}
              >
                Switch to Separate Reviewer
              </Link>
            </div>

            {activeCeiDecision && (
              <div
                data-testid="live-cei-evidence-summary"
                className="rounded-[var(--radius-btn)] border p-3 font-mono text-[11px] space-y-1 break-all"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
              >
                <div>authoritative workflow_id (result_id): {activeCeiDecision.result_id}</div>
                <div>status: {activeCeiDecision.status} · approval_required: {String(activeCeiDecision.approval_required)}</div>
                <div>prediction_id: {activeCeiDecision.prediction_id} · opt_result_id: {activeCeiDecision.optimization_result_id}</div>
                <div>storage_mode: {activeCeiDecision.mode} (adapter only) · evidence_digest (SHA-256): {activeCeiDecision.evidence_digest}</div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <label htmlFor="review-workflow-id" className="font-medium">Authoritative Workflow ID</label>
                <input
                  id="review-workflow-id"
                  data-testid="live-review-workflow-id"
                  value={workflowIdInput}
                  onChange={(e) => setWorkflowIdInput(e.target.value)}
                  placeholder="From GET /integrated-decisions/{id} result_id"
                  className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                />
              </div>
              <div className="space-y-1">
                <label htmlFor="review-evidence-sha" className="font-medium">Evidence SHA-256 Digest</label>
                <input
                  id="review-evidence-sha"
                  data-testid="live-review-evidence-sha"
                  value={evidenceShaInput}
                  onChange={(e) => setEvidenceShaInput(e.target.value)}
                  placeholder="From GET /integrated-decisions/{id} evidence_digest"
                  className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <span className="font-medium">Explicit Human Decision (never auto-selected)</span>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  data-testid="live-review-choose-approved"
                  aria-pressed={reviewDecision === 'approved'}
                  onClick={() => setReviewDecision('approved')}
                  className="inline-flex h-9 items-center gap-2 rounded-[var(--radius-btn)] border px-4 font-semibold cursor-pointer"
                  style={{
                    backgroundColor: reviewDecision === 'approved' ? 'var(--status-success-bg)' : 'var(--surface-subtle)',
                    borderColor: reviewDecision === 'approved' ? 'var(--status-success)' : 'var(--border)',
                    color: reviewDecision === 'approved' ? 'var(--status-success)' : 'var(--text-primary)',
                  }}
                >
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                  <span>Approve Proposal</span>
                </button>
                <button
                  type="button"
                  data-testid="live-review-choose-rejected"
                  aria-pressed={reviewDecision === 'rejected'}
                  onClick={() => setReviewDecision('rejected')}
                  className="inline-flex h-9 items-center gap-2 rounded-[var(--radius-btn)] border px-4 font-semibold cursor-pointer"
                  style={{
                    backgroundColor: reviewDecision === 'rejected' ? 'var(--status-error-bg)' : 'var(--surface-subtle)',
                    borderColor: reviewDecision === 'rejected' ? 'var(--status-error)' : 'var(--border)',
                    color: reviewDecision === 'rejected' ? 'var(--status-error)' : 'var(--text-primary)',
                  }}
                >
                  <XCircle className="h-4 w-4" aria-hidden="true" />
                  <span>Reject Proposal</span>
                </button>
              </div>
            </div>

            <div className="space-y-1">
              <label htmlFor="review-rationale" className="font-medium">Reviewer Rationale</label>
              <textarea
                id="review-rationale"
                data-testid="live-review-rationale"
                rows={2}
                value={rationale}
                onChange={(e) => setRationale(e.target.value)}
                placeholder="Document independent human verification rationale for audit trail..."
                className="w-full rounded-[var(--radius-btn)] border p-2.5 text-xs"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
              />
            </div>

            <Button
              variant="primary"
              size="md"
              disabled={!session || !workflowIdInput.trim() || !evidenceShaInput.trim() || !reviewDecision || !rationale.trim() || busyAction !== null}
              onClick={() => void handleSubmitReview()}
              data-testid="live-review-submit-btn"
            >
              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              <span>{busyAction === 'review' ? 'Recording Review...' : 'Record Operational Review'}</span>
            </Button>

            {lastOperationalReview && (
              <div
                data-testid="live-review-committed"
                className="rounded-[var(--radius-btn)] border p-3.5 font-mono text-[11px] space-y-1"
                style={{ backgroundColor: 'var(--status-success-bg)', borderColor: 'var(--status-success-border)' }}
              >
                <div className="font-bold">Operational Review Committed</div>
                <div>review_id: {lastOperationalReview.review_id}</div>
                <div>workflow_id: {lastOperationalReview.workflow_id} · decision: {lastOperationalReview.decision}</div>
                <div>opt_result_id: {lastOperationalReview.opt_result_id} · evidence_sha256: {lastOperationalReview.evidence_sha256.slice(0, 16)}…</div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function DecisionsPage() {
  return <WorkspaceMode live={LiveDecisionsWorkspace} demo={DemoDecisionsWorkspace} />;
}
