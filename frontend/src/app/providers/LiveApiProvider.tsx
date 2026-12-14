import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  TaqaMindApiError,
  taqamindApi,
  type JobKind,
  type LiveDataset,
  type LiveDatasetRevision,
  type LiveFactory,
  type LiveFinancialResult,
  type LiveIntegratedResult,
  type LiveJobResultLink,
  type LiveJobStatus,
  type LiveMappingDecision,
  type LiveModelActivation,
  type LiveModelInfo,
  type LiveOperationalReview,
  type LiveOptimizationResult,
  type LiveOrganization,
  type LivePredictionResult,
  type LiveReadinessResult,
  type LiveSession,
  type LiveTask,
} from '@/api/client';

export type RuntimeMode = 'live' | 'demo';

export interface TrackedLiveJob {
  readonly job_id: string;
  readonly kind: JobKind | string;
  readonly task_id: string;
  readonly state: string;
  readonly result_id: string | null;
  readonly results: readonly LiveJobResultLink[];
  readonly updated_at: string;
  readonly submitted_at: string;
}

export interface CeiCommittedLinks {
  readonly prediction_execution?: LiveJobResultLink;
  readonly indicative_financial_outcome?: LiveJobResultLink;
  readonly optimization_result?: LiveJobResultLink;
  readonly integrated_decision_evidence?: LiveJobResultLink;
}

interface PersistedJourneyRefs {
  organizationId?: string;
  factoryId?: string;
  taskId?: string;
  datasetId?: string;
  revisionId?: string;
  mappingApprovalId?: string;
  modelId?: string;
  predictionDatasetId?: string;
  predictionRevisionId?: string;
  predictionMappingApprovalId?: string;
  predictionId?: string;
  priceId?: string;
  allocationScenarioId?: string;
  schedulingScenarioId?: string;
  ceiEvidenceId?: string;
  ceiWorkflowId?: string;
  ceiEvidenceDigest?: string;
}

const MODE_STORAGE_KEY = 'taqamind.runtimeMode';
const REFS_STORAGE_KEY = 'taqamind.liveJourneyRefs';

function readStoredRefs(): PersistedJourneyRefs {
  try {
    const raw = window.sessionStorage.getItem(REFS_STORAGE_KEY);
    if (!raw) return {};
    return JSON.parse(raw) as PersistedJourneyRefs;
  } catch {
    return {};
  }
}

function writeStoredRefs(next: PersistedJourneyRefs): void {
  try {
    window.sessionStorage.setItem(REFS_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore storage errors
  }
}

export interface LiveApiContextValue {
  readonly runtimeMode: RuntimeMode;
  readonly backendReachable: boolean | null;
  readonly sessionChecked: boolean;
  readonly session: LiveSession | null;
  readonly authError: string | null;
  readonly setRuntimeMode: (mode: RuntimeMode) => void;
  readonly loginLive: (creds: {
    readonly identifier: string;
    readonly password: string;
    readonly organization_id?: string;
  }) => Promise<LiveSession>;
  readonly logoutLive: () => Promise<void>;
  readonly refreshSession: (expected?: LiveSession) => Promise<LiveSession | null>;
  readonly handleUnauthorized: () => void;

  // Scope & Catalog
  readonly organizations: readonly LiveOrganization[];
  readonly activeOrgId: string;
  readonly setActiveOrgId: (id: string) => void;
  readonly factories: readonly LiveFactory[];
  readonly activeFactoryId: string;
  readonly setActiveFactoryId: (id: string) => void;
  readonly activeFactory: LiveFactory | null;
  readonly scientificTasks: readonly LiveTask[];
  readonly activeTaskId: string;
  readonly setActiveTaskId: (id: string) => void;
  readonly refreshScopeData: () => Promise<void>;

  // Data Workspace
  readonly datasets: readonly LiveDataset[];
  readonly activeDataset: LiveDataset | null;
  readonly setActiveDataset: (d: LiveDataset | null) => void;
  readonly revisions: readonly LiveDatasetRevision[];
  readonly refreshDatasets: () => Promise<boolean>;
  readonly refreshRevisions: (datasetId: string) => Promise<boolean>;
  readonly activeRevisionId: string;
  readonly setActiveRevisionId: (id: string) => void;
  readonly activeMappingApproval: LiveMappingDecision | null;
  readonly setActiveMappingApproval: (m: LiveMappingDecision | null) => void;
  readonly activeReadiness: LiveReadinessResult | null;
  readonly setActiveReadiness: (r: LiveReadinessResult | null) => void;

  // ML Studio
  readonly activeModel: LiveModelInfo | null;
  readonly setActiveModel: (m: LiveModelInfo | null) => void;
  readonly lastActivation: LiveModelActivation | null;
  readonly setLastActivation: (a: LiveModelActivation | null) => void;
  readonly predictionRevisionId: string;
  readonly setPredictionRevisionId: (id: string) => void;
  readonly predictionMappingApproval: LiveMappingDecision | null;
  readonly setPredictionMappingApproval: (m: LiveMappingDecision | null) => void;
  readonly activePrediction: LivePredictionResult | null;
  readonly setActivePrediction: (p: LivePredictionResult | null) => void;

  // BA, OR, CEI
  readonly activePriceId: string;
  readonly setActivePriceId: (id: string) => void;
  readonly activeFinancialResult: LiveFinancialResult | null;
  readonly setActiveFinancialResult: (r: LiveFinancialResult | null) => void;
  readonly activeScenarioId: string;
  readonly setActiveScenarioId: (id: string) => void;
  readonly activeOptimizationResult: LiveOptimizationResult | null;
  readonly setActiveOptimizationResult: (r: LiveOptimizationResult | null) => void;
  readonly activeCeiLinks: CeiCommittedLinks | null;
  readonly setActiveCeiLinks: (links: CeiCommittedLinks | null) => void;
  readonly activeCeiDecision: LiveIntegratedResult | null;
  readonly setActiveCeiDecision: (d: LiveIntegratedResult | null) => void;
  readonly lastOperationalReview: LiveOperationalReview | null;
  readonly setLastOperationalReview: (r: LiveOperationalReview | null) => void;

  // Jobs tracking
  readonly trackedJobs: readonly TrackedLiveJob[];
  readonly upsertTrackedJob: (job: LiveJobStatus, meta?: { kind?: string; task_id?: string }) => void;

  // Persisted refs for cross-user reviewer handoff
  readonly journeyRefs: PersistedJourneyRefs;
  readonly updateJourneyRefs: (patch: Partial<PersistedJourneyRefs>) => void;
}

const LiveApiContext = createContext<LiveApiContextValue | null>(null);

export function LiveApiProvider({ children }: { readonly children: ReactNode }) {
  const [runtimeMode, setRuntimeModeState] = useState<RuntimeMode>(() => {
    try {
      const saved = window.localStorage.getItem(MODE_STORAGE_KEY);
      if (saved === 'live' || saved === 'demo') return saved;
    } catch {
      // ignore
    }
    if (typeof window !== 'undefined' && window.location.protocol === 'https:') {
      return 'live';
    }
    return 'demo';
  });

  const [backendReachable, setBackendReachable] = useState<boolean | null>(null);
  const [sessionChecked, setSessionChecked] = useState(false);
  const [session, setSession] = useState<LiveSession | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  const [journeyRefs, setJourneyRefs] = useState<PersistedJourneyRefs>(() => readStoredRefs());

  const [organizations, setOrganizations] = useState<readonly LiveOrganization[]>([]);
  const [activeOrgId, setActiveOrgIdState] = useState<string>(() => readStoredRefs().organizationId ?? '');
  const [factories, setFactories] = useState<readonly LiveFactory[]>([]);
  const [activeFactoryId, setActiveFactoryIdState] = useState<string>(() => readStoredRefs().factoryId ?? '');
  const [scientificTasks, setScientificTasks] = useState<readonly LiveTask[]>([]);
  const [activeTaskId, setActiveTaskIdState] = useState<string>(
    () => readStoredRefs().taskId ?? 'pre_production_waste_kg',
  );

  const [datasets, setDatasets] = useState<readonly LiveDataset[]>([]);
  const [activeDataset, setActiveDataset] = useState<LiveDataset | null>(null);
  const [revisions, setRevisions] = useState<readonly LiveDatasetRevision[]>([]);
  const [activeRevisionId, setActiveRevisionIdState] = useState<string>(() => readStoredRefs().revisionId ?? '');
  const [activeMappingApproval, setActiveMappingApproval] = useState<LiveMappingDecision | null>(null);
  const [activeReadiness, setActiveReadiness] = useState<LiveReadinessResult | null>(null);

  const [activeModel, setActiveModel] = useState<LiveModelInfo | null>(null);
  const [lastActivation, setLastActivation] = useState<LiveModelActivation | null>(null);
  const [predictionRevisionId, setPredictionRevisionIdState] = useState<string>(
    () => readStoredRefs().predictionRevisionId ?? '',
  );
  const [predictionMappingApproval, setPredictionMappingApproval] = useState<LiveMappingDecision | null>(null);
  const [activePrediction, setActivePrediction] = useState<LivePredictionResult | null>(null);

  const [activePriceId, setActivePriceIdState] = useState<string>(() => readStoredRefs().priceId ?? '');
  const [activeFinancialResult, setActiveFinancialResult] = useState<LiveFinancialResult | null>(null);
  const [activeScenarioId, setActiveScenarioIdState] = useState<string>(
    () => readStoredRefs().allocationScenarioId ?? '',
  );
  const [activeOptimizationResult, setActiveOptimizationResult] = useState<LiveOptimizationResult | null>(null);
  const [activeCeiLinks, setActiveCeiLinks] = useState<CeiCommittedLinks | null>(null);
  const [activeCeiDecision, setActiveCeiDecision] = useState<LiveIntegratedResult | null>(null);
  const [lastOperationalReview, setLastOperationalReview] = useState<LiveOperationalReview | null>(null);
  const [trackedJobs, setTrackedJobs] = useState<readonly TrackedLiveJob[]>([]);

  const updateJourneyRefs = useCallback((patch: Partial<PersistedJourneyRefs>) => {
    setJourneyRefs((prev) => {
      const next = { ...prev, ...patch };
      writeStoredRefs(next);
      return next;
    });
  }, []);

  const setRuntimeMode = useCallback((mode: RuntimeMode) => {
    setRuntimeModeState(mode);
    try {
      window.localStorage.setItem(MODE_STORAGE_KEY, mode);
    } catch {
      // ignore
    }
  }, []);

  const handleUnauthorized = useCallback(() => {
    setSession(null);
    setAuthError('Session expired or unauthenticated (HTTP 401). Please sign in.');
  }, []);

  const setActiveOrgId = useCallback(
    (id: string) => {
      setActiveOrgIdState(id);
      updateJourneyRefs({ organizationId: id });
    },
    [updateJourneyRefs],
  );

  const setActiveFactoryId = useCallback(
    (id: string) => {
      setActiveFactoryIdState(id);
      updateJourneyRefs({ factoryId: id });
    },
    [updateJourneyRefs],
  );

  const setActiveTaskId = useCallback(
    (id: string) => {
      setActiveTaskIdState(id);
      updateJourneyRefs({ taskId: id });
    },
    [updateJourneyRefs],
  );

  const setActiveRevisionId = useCallback(
    (id: string) => {
      setActiveRevisionIdState(id);
      updateJourneyRefs({ revisionId: id });
    },
    [updateJourneyRefs],
  );

  const setPredictionRevisionId = useCallback(
    (id: string) => {
      setPredictionRevisionIdState(id);
      updateJourneyRefs({ predictionRevisionId: id });
    },
    [updateJourneyRefs],
  );

  const setActivePriceId = useCallback(
    (id: string) => {
      setActivePriceIdState(id);
      updateJourneyRefs({ priceId: id });
    },
    [updateJourneyRefs],
  );

  const setActiveScenarioId = useCallback(
    (id: string) => {
      setActiveScenarioIdState(id);
      updateJourneyRefs({ allocationScenarioId: id });
    },
    [updateJourneyRefs],
  );

  const upsertTrackedJob = useCallback(
    (job: LiveJobStatus, meta?: { kind?: string; task_id?: string }) => {
      setTrackedJobs((prev) => {
        const idx = prev.findIndex((j) => j.job_id === job.job_id);
        const existing = idx >= 0 ? prev[idx] : undefined;
        const entry: TrackedLiveJob = {
          job_id: job.job_id,
          kind: meta?.kind ?? existing?.kind ?? 'job',
          task_id: meta?.task_id ?? existing?.task_id ?? activeTaskId,
          state: job.state,
          result_id: job.result_id ?? null,
          results: job.results ?? [],
          updated_at: job.updated_at,
          submitted_at: existing?.submitted_at ?? job.updated_at,
        };
        if (idx >= 0) {
          const copy = [...prev];
          copy[idx] = entry;
          return copy;
        }
        return [entry, ...prev];
      });
    },
    [activeTaskId],
  );

  const refreshSession = useCallback(async (expected?: LiveSession): Promise<LiveSession | null> => {
    try {
      const s = await taqamindApi.getSession();
      if (expected && s.user_id !== expected.user_id) {
        setSession(null);
        setAuthError('Account changed in another tab. Sign in again. No file was sent.');
        return null;
      }
      if (!expected || expected.csrf_token !== s.csrf_token) setSession(s);
      setAuthError(null);
      setBackendReachable(true);
      return s;
    } catch (err) {
      if (err instanceof TaqaMindApiError && err.status === 401) {
        setSession(null);
        setBackendReachable(true);
        return null;
      }
      setSession(null);
      return null;
    } finally {
      setSessionChecked(true);
    }
  }, []);

  const refreshScopeData = useCallback(async () => {
    if (!session) return;
    try {
      const [orgPage, tasks] = await Promise.all([
        taqamindApi.listOrganizations(handleUnauthorized),
        taqamindApi.listScientificTasks(handleUnauthorized),
      ]);
      setOrganizations(orgPage.items);
      setScientificTasks(tasks);

      const chosenOrg =
        orgPage.items.find((o) => o.organization_id === activeOrgId)?.organization_id ??
        orgPage.items[0]?.organization_id ??
        '';
      if (chosenOrg) {
        setActiveOrgId(chosenOrg);
        const facPage = await taqamindApi.listFactories(chosenOrg, handleUnauthorized);
        setFactories(facPage.items);
        const chosenFac =
          facPage.items.find((f) => f.factory_id === activeFactoryId)?.factory_id ??
          '';
        if (chosenFac !== activeFactoryId) {
          setActiveFactoryId(chosenFac);
        }
      }
      if (tasks.length > 0 && !tasks.some((t) => t.task_id === activeTaskId)) {
        setActiveTaskId(tasks[0]!.task_id);
      }
    } catch {
      // Surface via page-level actions; never fabricate fallback data
    }
  }, [session, activeOrgId, activeFactoryId, activeTaskId, handleUnauthorized, setActiveOrgId, setActiveFactoryId, setActiveTaskId]);

  const scopeKey = JSON.stringify([session?.user_id, activeOrgId, activeFactoryId]);
  const currentScope = useRef(scopeKey);
  useEffect(() => {
    currentScope.current = scopeKey;
    setDatasets([]);
    setRevisions([]);
    setActiveDataset(null);
    setActiveRevisionIdState('');
    setActiveMappingApproval(null);
    setActiveReadiness(null);
  }, [scopeKey]);

  const refreshDatasets = useCallback(async () => {
    if (!session || !activeOrgId || !activeFactoryId) return false;
    try {
      const page = await taqamindApi.listDatasets(activeOrgId, activeFactoryId, handleUnauthorized);
      if (scopeKey === currentScope.current) setDatasets(page.items);
      return scopeKey === currentScope.current;
    } catch {
      return false;
    }
  }, [scopeKey, session, activeOrgId, activeFactoryId, handleUnauthorized]);

  const refreshRevisions = useCallback(
    async (datasetId: string) => {
      if (!session || !activeOrgId || !activeFactoryId || !datasetId) return false;
      try {
        const page = await taqamindApi.listDatasetRevisions(
          activeOrgId,
          activeFactoryId,
          datasetId,
          handleUnauthorized,
        );
        if (scopeKey === currentScope.current) setRevisions(page.items);
        return scopeKey === currentScope.current;
      } catch {
        return false;
      }
    },
    [scopeKey, session, activeOrgId, activeFactoryId, handleUnauthorized],
  );

  // Probe live backend liveness and restore browser-managed session cookie on startup
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const liveness = await taqamindApi.getLiveness();
        if (cancelled) return;
        if (liveness?.status !== 'live') {
          setBackendReachable(false);
          setSessionChecked(true);
          return;
        }
        setBackendReachable(true);
        // Automatically switch to live mode if backend is reachable and user didn't explicitly pin demo
        let savedMode: string | null = null;
        try {
          savedMode = window.localStorage.getItem(MODE_STORAGE_KEY);
        } catch {
          savedMode = null;
        }
        if (!savedMode) {
          setRuntimeModeState('live');
        }
        await refreshSession();
      } catch {
        if (!cancelled) {
          setBackendReachable(false);
          setSessionChecked(true);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [refreshSession]);

  // Load authorized organizations, factories, and tasks when authenticated
  useEffect(() => {
    if (runtimeMode === 'live' && session) {
      void refreshScopeData();
    }
  }, [runtimeMode, session, refreshScopeData]);

  // Load real datasets when factory changes
  useEffect(() => {
    if (runtimeMode === 'live' && session && activeOrgId && activeFactoryId) {
      void refreshDatasets();
    }
  }, [runtimeMode, session, activeOrgId, activeFactoryId, refreshDatasets]);

  const loginLive = useCallback(
    async (creds: {
      readonly identifier: string;
      readonly password: string;
      readonly organization_id?: string;
    }): Promise<LiveSession> => {
      const s = await taqamindApi.login(creds);
      setSession(s);
      setAuthError(null);
      setBackendReachable(true);
      setRuntimeMode('live');
      setFactories([]);
      setOrganizations([]);
      setActiveOrgIdState(creds.organization_id ?? '');
      setActiveFactoryIdState('');
      setJourneyRefs({});
      writeStoredRefs({});
      setTrackedJobs([]);
      setDatasets([]);
      setRevisions([]);
      return s;
    },
    [setRuntimeMode],
  );

  const logoutLive = useCallback(async () => {
    if (session?.csrf_token) {
      try {
        await taqamindApi.logout(session.csrf_token);
      } catch {
        // Clear local session state even if cookie already expired
      }
    }
    setSession(null);
    setOrganizations([]);
    setFactories([]);
    setDatasets([]);
    setRevisions([]);
  }, [session]);

  const activeFactory = useMemo(
    () => factories.find((f) => f.factory_id === activeFactoryId) ?? null,
    [factories, activeFactoryId],
  );

  const value = useMemo<LiveApiContextValue>(
    () => ({
      runtimeMode,
      backendReachable,
      sessionChecked,
      session,
      authError,
      setRuntimeMode,
      loginLive,
      logoutLive,
      refreshSession,
      handleUnauthorized,
      organizations,
      activeOrgId,
      setActiveOrgId,
      factories,
      activeFactoryId,
      setActiveFactoryId,
      activeFactory,
      scientificTasks,
      activeTaskId,
      setActiveTaskId,
      refreshScopeData,
      datasets,
      activeDataset,
      setActiveDataset,
      revisions,
      refreshDatasets,
      refreshRevisions,
      activeRevisionId,
      setActiveRevisionId,
      activeMappingApproval,
      setActiveMappingApproval,
      activeReadiness,
      setActiveReadiness,
      activeModel,
      setActiveModel,
      lastActivation,
      setLastActivation,
      predictionRevisionId,
      setPredictionRevisionId,
      predictionMappingApproval,
      setPredictionMappingApproval,
      activePrediction,
      setActivePrediction,
      activePriceId,
      setActivePriceId,
      activeFinancialResult,
      setActiveFinancialResult,
      activeScenarioId,
      setActiveScenarioId,
      activeOptimizationResult,
      setActiveOptimizationResult,
      activeCeiLinks,
      setActiveCeiLinks,
      activeCeiDecision,
      setActiveCeiDecision,
      lastOperationalReview,
      setLastOperationalReview,
      trackedJobs,
      upsertTrackedJob,
      journeyRefs,
      updateJourneyRefs,
    }),
    [
      runtimeMode,
      backendReachable,
      sessionChecked,
      session,
      authError,
      setRuntimeMode,
      loginLive,
      logoutLive,
      refreshSession,
      handleUnauthorized,
      organizations,
      activeOrgId,
      setActiveOrgId,
      factories,
      activeFactoryId,
      setActiveFactoryId,
      activeFactory,
      scientificTasks,
      activeTaskId,
      setActiveTaskId,
      refreshScopeData,
      datasets,
      activeDataset,
      revisions,
      refreshDatasets,
      refreshRevisions,
      activeRevisionId,
      setActiveRevisionId,
      activeMappingApproval,
      activeReadiness,
      activeModel,
      lastActivation,
      predictionRevisionId,
      setPredictionRevisionId,
      predictionMappingApproval,
      activePrediction,
      activePriceId,
      setActivePriceId,
      activeFinancialResult,
      activeScenarioId,
      setActiveScenarioId,
      activeOptimizationResult,
      activeCeiLinks,
      activeCeiDecision,
      lastOperationalReview,
      trackedJobs,
      upsertTrackedJob,
      journeyRefs,
      updateJourneyRefs,
    ],
  );

  return <LiveApiContext.Provider value={value}>{children}</LiveApiContext.Provider>;
}

export function useLiveApi(): LiveApiContextValue {
  const ctx = useContext(LiveApiContext);
  if (!ctx) throw new Error('useLiveApi must be used within LiveApiProvider');
  return ctx;
}
