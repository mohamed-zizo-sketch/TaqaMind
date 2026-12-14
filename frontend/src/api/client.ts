import type { MonitorData } from '@/features/ml/FactoryMonitor';
import type {Measurement, PerformanceData} from '../features/ml/Performance';
import type { CostEstimate, BakeryReport, PlanInput, PlanResult } from './bakery';
import type { components, paths } from '@/contracts/openapi-local';

export type ApiSchemas = components['schemas'];
export type ApiPaths = paths;

export type LiveSession = ApiSchemas['Session'];
export type LiveOrganization = ApiSchemas['Organization'];
export type LiveFactory = ApiSchemas['Factory'];
export type LiveTask = ApiSchemas['Task'];
export type LiveDataset = ApiSchemas['Dataset'];
export type LiveDatasetRevision = ApiSchemas['DatasetRevision'];
export type LiveMappingCommand = ApiSchemas['MappingCommand'];
export type LiveMappingDecision = ApiSchemas['MappingDecision'];
export type LiveReadinessResult = ApiSchemas['ReadinessResult'];
export type LiveJobCommand = ApiSchemas['JobCommand'];
export type LiveJobStatus = ApiSchemas['JobStatus'];
export type LiveJobResultLink = ApiSchemas['JobResultLink'];
export type LiveModelInfo = ApiSchemas['ModelInfo'];
export type LiveModelActivationCommand = ApiSchemas['ModelActivationCommand'];
export type LiveModelActivation = ApiSchemas['ModelActivation'];
export type LivePredictionResult = ApiSchemas['PredictionResult'];
export type LivePredictionRow = ApiSchemas['PredictionRow'];
export type LiveFinancialResult = ApiSchemas['FinancialResult'];
export type LiveOptimizationResult = ApiSchemas['OptimizationResult'];
export type LiveIntegratedResult = ApiSchemas['IntegratedResult'];
export type LiveReviewCommand = ApiSchemas['ReviewCommand'];
export type LiveOperationalReview = ApiSchemas['OperationalReview'];
export type LiveErrorEnvelope = ApiSchemas['ErrorEnvelope'];

export type JobKind =
  | 'dataset_readiness'
  | 'training'
  | 'prediction'
  | 'valuation'
  | 'optimization'
  | 'integrated_decision';

export type ResultKind =
  | 'dataset_validation_readiness'
  | 'model_version'
  | 'prediction_execution'
  | 'indicative_financial_outcome'
  | 'optimization_result'
  | 'integrated_decision_evidence';

export class TaqaMindApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly fields: readonly { location: readonly (string | number)[]; code: string }[];

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null = null,
    fields: readonly { location: readonly (string | number)[]; code: string }[] = [],
  ) {
    super(message);
    this.name = 'TaqaMindApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.fields = fields;
  }

  get detail(): string {
    return this.message;
  }

  get userSummary(): string {
    const fieldNote =
      this.fields.length > 0
        ? ` (${this.fields.map((f) => `${f.location.join('.')}: ${f.code}`).join(', ')})`
        : '';
    return `[HTTP ${this.status}] ${this.message}${fieldNote}`;
  }
}

export function createIdempotencyKey(prefix: string): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function createUuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return '00000000-0000-4000-8000-000000000001';
}

interface RequestOptions {
  readonly method?: 'GET' | 'POST';
  readonly headers?: Record<string, string>;
  readonly body?: BodyInit | null;
  readonly csrfToken?: string | null | undefined;
  readonly idempotencyKey?: string | undefined;
  readonly onUnauthorized?: (() => void) | undefined;
  readonly maxRetries429?: number;
}

const API_BASE = '/api/v1';

async function sleep(ms: number): Promise<void> {
  await new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function apiRequest<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const {
    method = 'GET',
    headers = {},
    body = null,
    csrfToken,
    idempotencyKey,
    onUnauthorized,
    maxRetries429 = 2,
  } = opts;

  const finalHeaders: Record<string, string> = { ...headers };
  if (method !== 'GET' && csrfToken) {
    finalHeaders['X-CSRF-Token'] = csrfToken;
  }
  if (idempotencyKey) {
    finalHeaders['Idempotency-Key'] = idempotencyKey;
  }

  let attempt = 0;
  while (true) {
    let response: Response;
    try {
      response = await fetch(`${API_BASE}${path}`, {
        method,
        credentials: 'include',
        headers: finalHeaders,
        body,
      });
    } catch (networkErr) {
      throw new TaqaMindApiError(
        0,
        'NETWORK_ERROR',
        networkErr instanceof Error ? networkErr.message : 'Unable to reach /api/v1 backend.',
      );
    }

    if (response.status === 429 && attempt < maxRetries429) {
      attempt += 1;
      const retryAfterSec = Number(response.headers.get('Retry-After'));
      const delayMs = Number.isFinite(retryAfterSec) && retryAfterSec > 0
        ? Math.min(retryAfterSec * 1000, 4000)
        : 600 * attempt;
      await sleep(delayMs);
      continue;
    }

    if (response.status === 204) {
      return undefined as T;
    }

    const contentType = response.headers.get('content-type') ?? '';
    const isJson = contentType.includes('application/json');
    const payload = isJson ? ((await response.json().catch(() => null)) as unknown) : null;

    if (!response.ok) {
      if (response.status === 401 && onUnauthorized) {
        onUnauthorized();
      }
      const env = payload as Partial<LiveErrorEnvelope> | null;
      throw new TaqaMindApiError(
        response.status,
        env?.code ?? `HTTP_${response.status}`,
        env?.message ?? response.statusText ?? `Request failed with HTTP ${response.status}`,
        env?.request_id ?? null,
        Array.isArray(env?.fields) ? env.fields : [],
      );
    }

    if (!isJson || payload === null) {
      throw new TaqaMindApiError(
        response.status,
        'NON_JSON_RESPONSE',
        `Expected JSON from ${API_BASE}${path} (received ${contentType || 'unknown content-type'}).`,
      );
    }

    return payload as T;
  }
}

function factoryBase(orgId: string, factoryId: string): string {
  return `/organizations/${encodeURIComponent(orgId)}/factories/${encodeURIComponent(factoryId)}`;
}

import type {Stamp} from './bakery';
export const taqamindApi = {
  performance:(org:string,factory:string,model:string,prediction:string,csrfToken:string,onUnauthorized:()=>void,body?:Measurement)=>
    apiRequest<PerformanceData>(factoryBase(org,factory)+'/models/'+model+'/predictions/'+prediction+'/performance',{
      method:'POST',csrfToken,onUnauthorized,headers:{'Content-Type':'application/json'},body:JSON.stringify(body??null)
    }),
  reviewNote:(org:string,factory:string,model:string,prediction:string,csrfToken:string,note:string,onUnauthorized:()=>void,revision:number)=>
    apiRequest<Stamp>(factoryBase(org,factory)+'/models/'+model+'/predictions/'+prediction+'/review-note',{
     method:'POST',csrfToken,onUnauthorized,headers:{'Content-Type':'application/json','X-Report-Revision':String(revision)},body:JSON.stringify({note})
    }),
  cost:(org:string,factory:string,model:string,prediction:string,csrfToken:string,material:string,current:string,onUnauthorized:()=>void,revision:number)=>
    apiRequest<CostEstimate & Stamp>(factoryBase(org,factory)+'/models/'+model+'/predictions/'+prediction+'/cost',{
      method:'POST',csrfToken,onUnauthorized,headers:{'Content-Type':'application/json','X-Report-Revision':String(revision)},body:JSON.stringify({material,current})
    }),
  scenario:(org:string,factory:string,model:string,prediction:string,csrfToken:string,body:PlanInput,onUnauthorized:()=>void,revision:number)=>
    apiRequest<PlanResult & Stamp>(factoryBase(org,factory)+'/models/'+model+'/predictions/'+prediction+'/scenario',{
     method:'POST',csrfToken,onUnauthorized,headers:{'Content-Type':'application/json','X-Report-Revision':String(revision)},body:JSON.stringify(body)
    }),
  factoryMonitor:(org:string,factory:string,onUnauthorized:()=>void)=>apiRequest<MonitorData>(factoryBase(org,factory)+'/factory-monitor',{onUnauthorized}),
  bakeryReport: (org:string, factory:string, model:string, prediction:string, onUnauthorized:()=>void,history=false) => {
    const qs=new URLSearchParams();
    if(history)qs.set("include_history","true");
    if (model) qs.set('model_id',model);
    if (prediction) qs.set('prediction_id',prediction);
    return apiRequest<BakeryReport>(factoryBase(org,factory)+'/ml-workspace?'+qs.toString(),{onUnauthorized});
  },
  getLiveness: () => apiRequest<ApiSchemas['LiveStatus']>('/health/live'),
  getReadiness: () => apiRequest<ApiSchemas['ReadyStatus']>('/health/ready'),
  listScientificTasks: (onUnauthorized?: () => void) =>
    apiRequest<LiveTask[]>('/scientific-tasks', { onUnauthorized }),

  login: (body: ApiSchemas['Login']) =>
    apiRequest<LiveSession>('/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),

  getSession: () => apiRequest<LiveSession>('/auth/session'),

  logout: (csrfToken: string) =>
    apiRequest<void>('/auth/logout', {
      method: 'POST',
      csrfToken,
    }),

  listOrganizations: (onUnauthorized?: () => void) =>
    apiRequest<ApiSchemas['Page_Organization_']>('/organizations', { onUnauthorized }),

  listFactories: (orgId: string, onUnauthorized?: () => void) =>
    apiRequest<ApiSchemas['Page_Factory_']>(
      `/organizations/${encodeURIComponent(orgId)}/factories`,
      { onUnauthorized },
    ),

  listDatasets: (orgId: string, factoryId: string, onUnauthorized?: () => void) =>
    apiRequest<ApiSchemas['Page_Dataset_']>(`${factoryBase(orgId, factoryId)}/datasets`, {
      onUnauthorized,
    }),

  getDataset: (orgId: string, factoryId: string, datasetId: string, onUnauthorized?: () => void) =>
    apiRequest<LiveDataset>(
      `${factoryBase(orgId, factoryId)}/datasets/${encodeURIComponent(datasetId)}`,
      { onUnauthorized },
    ),

  listDatasetRevisions: (
    orgId: string,
    factoryId: string,
    datasetId: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<ApiSchemas['Page_DatasetRevision_']>(
      `${factoryBase(orgId, factoryId)}/datasets/${encodeURIComponent(datasetId)}/revisions`,
      { onUnauthorized },
    ),

  uploadDataset: (
    orgId: string,
    factoryId: string,
    params: {
      readonly taskId: string;
      readonly processCode?: string | undefined;
      readonly purpose?: 'training' | 'prediction' | undefined;
      readonly syntheticReference?: boolean | undefined;
      readonly modelId?: string | undefined;
      readonly filename: string;
      readonly csvText: string | File;
      readonly idempotencyKey: string;
      readonly csrfToken: string;
    },
    onUnauthorized?: () => void,
  ) => {
    const qs = new URLSearchParams();
    qs.set('task_id', params.taskId);
    if (params.processCode) qs.set('process_code', params.processCode);
    if (params.purpose) qs.set('purpose', params.purpose);
    if (params.syntheticReference !== undefined) {
      qs.set('synthetic_reference', params.syntheticReference ? 'true' : 'false');
    }
    if (params.modelId) qs.set('model_id', params.modelId);

    return apiRequest<LiveDataset>(`${factoryBase(orgId, factoryId)}/datasets?${qs.toString()}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'text/csv',
        'X-Filename': encodeURIComponent(params.filename.normalize('NFC')),
      },
      body: params.csvText,
      csrfToken: params.csrfToken,
      idempotencyKey: params.idempotencyKey,
      onUnauthorized,
    });
  },

  approveDatasetMapping: (
    orgId: string,
    factoryId: string,
    revisionId: string,
    body: LiveMappingCommand,
    csrfToken: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveMappingDecision>(
      `${factoryBase(orgId, factoryId)}/revisions/${encodeURIComponent(revisionId)}/mapping-approvals`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        csrfToken,
        onUnauthorized,
      },
    ),

  getDatasetReadiness: (
    orgId: string,
    factoryId: string,
    revisionId: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveReadinessResult>(
      `${factoryBase(orgId, factoryId)}/revisions/${encodeURIComponent(revisionId)}/readiness`,
      { onUnauthorized },
    ),

  submitJob: (
    orgId: string,
    factoryId: string,
    command: LiveJobCommand,
    csrfToken: string,
    idempotencyKey: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveJobStatus>(`${factoryBase(orgId, factoryId)}/jobs`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(command),
      csrfToken,
      idempotencyKey,
      onUnauthorized,
    }),

  getJob: (orgId: string, factoryId: string, jobId: string, onUnauthorized?: () => void) =>
    apiRequest<LiveJobStatus>(
      `${factoryBase(orgId, factoryId)}/jobs/${encodeURIComponent(jobId)}`,
      { onUnauthorized },
    ),

  cancelJob: (
    orgId: string,
    factoryId: string,
    jobId: string,
    csrfToken: string,
    idempotencyKey: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveJobStatus>(
      `${factoryBase(orgId, factoryId)}/jobs/${encodeURIComponent(jobId)}/cancellation`,
      {
        method: 'POST',
        csrfToken,
        idempotencyKey,
        onUnauthorized,
      },
    ),

  getModel: (orgId: string, factoryId: string, modelId: string, onUnauthorized?: () => void) =>
    apiRequest<LiveModelInfo>(
      `${factoryBase(orgId, factoryId)}/models/${encodeURIComponent(modelId)}`,
      { onUnauthorized },
    ),

  activateModel: (
    orgId: string,
    factoryId: string,
    modelId: string,
    command: LiveModelActivationCommand,
    csrfToken: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveModelActivation>(
      `${factoryBase(orgId, factoryId)}/models/${encodeURIComponent(modelId)}/activation`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(command),
        csrfToken,
        onUnauthorized,
      },
    ),

  getPrediction: (
    orgId: string,
    factoryId: string,
    predictionId: string,
    params?: { readonly cursor?: string | undefined; readonly limit?: number | undefined },
    onUnauthorized?: () => void,
  ) => {
    const qs = new URLSearchParams();
    if (params?.cursor) qs.set('cursor', params.cursor);
    if (params?.limit) qs.set('limit', String(params.limit));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return apiRequest<LivePredictionResult>(
      `${factoryBase(orgId, factoryId)}/predictions/${encodeURIComponent(predictionId)}${suffix}`,
      { onUnauthorized },
    );
  },

  getFinancialResult: (
    orgId: string,
    factoryId: string,
    resultId: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveFinancialResult>(
      `${factoryBase(orgId, factoryId)}/financial-results/${encodeURIComponent(resultId)}`,
      { onUnauthorized },
    ),

  getOptimizationResult: (
    orgId: string,
    factoryId: string,
    resultId: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveOptimizationResult>(
      `${factoryBase(orgId, factoryId)}/optimization-results/${encodeURIComponent(resultId)}`,
      { onUnauthorized },
    ),

  getIntegratedDecision: (
    orgId: string,
    factoryId: string,
    evidenceId: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveIntegratedResult>(
      `${factoryBase(orgId, factoryId)}/integrated-decisions/${encodeURIComponent(evidenceId)}`,
      { onUnauthorized },
    ),

  recordOperationalReview: (
    orgId: string,
    factoryId: string,
    workflowId: string,
    command: LiveReviewCommand,
    csrfToken: string,
    idempotencyKey: string,
    onUnauthorized?: () => void,
  ) =>
    apiRequest<LiveOperationalReview>(
      `${factoryBase(orgId, factoryId)}/integrated-decisions/${encodeURIComponent(workflowId)}/review`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(command),
        csrfToken,
        idempotencyKey,
        onUnauthorized,
      },
    ),

  pollJobUntilTerminal: async (
    orgId: string,
    factoryId: string,
    jobId: string,
    onUpdate?: (status: LiveJobStatus) => void,
    onUnauthorized?: () => void,
    timeoutMs = 120_000,
  ): Promise<LiveJobStatus> => {
    const deadline = Date.now() + timeoutMs;
    const nonTerminal = new Set(['queued', 'running', 'retry_wait', 'leased']);
    let latest: LiveJobStatus;
    while (true) {
      latest = await taqamindApi.getJob(orgId, factoryId, jobId, onUnauthorized);
      onUpdate?.(latest);
      if (!nonTerminal.has(latest.state) || Date.now() >= deadline) {
        return latest;
      }
      await sleep(600);
    }
  },
};

export function findResultByKind(
  results: readonly LiveJobResultLink[] | undefined,
  kind: ResultKind,
): LiveJobResultLink | undefined {
  return results?.find((entry) => entry.result_kind === kind);
}

