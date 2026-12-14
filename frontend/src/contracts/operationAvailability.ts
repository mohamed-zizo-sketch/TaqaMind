/**
 * Authoritative BE-WP03-A Academic Operation Availability Matrix (24 Operations)
 * Derived from Central-Review-accepted api/openapi-local.json & handover/frontend.md.
 * Supports 6 academic job kinds: dataset_readiness, training, prediction, valuation,
 * optimization, integrated_decision, plus explicit separate-human model activation.
 */

export type OperationAvailabilityStatus = 'IMPLEMENTED_AND_VERIFIED' | 'UNAVAILABLE';

export interface OperationAvailabilityEntry {
  readonly operationId: string;
  readonly method: 'GET' | 'POST';
  readonly path: string;
  readonly defaultScopeStatus: OperationAvailabilityStatus;
  readonly isolatedIntakeStatus: OperationAvailabilityStatus;
  readonly reason: string | null;
}

export const PROVISIONAL_CONTRACT_STATUS = 'BE_WP03_A_ACADEMIC_ACCEPTED' as const;

export const OPERATION_AVAILABILITY: readonly OperationAvailabilityEntry[] = [
  {
    operationId: 'activateModel',
    method: 'POST',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/models/{resource_id}/activation',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'approveDatasetMapping',
    method: 'POST',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/revisions/{resource_id}/mapping-approvals',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'cancelJob',
    method: 'POST',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/jobs/{resource_id}/cancellation',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getDataset',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/datasets/{resource_id}',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getDatasetReadiness',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/revisions/{resource_id}/readiness',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getFinancialResult',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/financial-results/{resource_id}',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getIntegratedDecision',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/integrated-decisions/{resource_id}',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getJob',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/jobs/{resource_id}',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getLiveness',
    method: 'GET',
    path: '/api/v1/health/live',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getModel',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/models/{resource_id}',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getOptimizationResult',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/optimization-results/{resource_id}',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getPrediction',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/predictions/{resource_id}',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getReadiness',
    method: 'GET',
    path: '/api/v1/health/ready',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'getSession',
    method: 'GET',
    path: '/api/v1/auth/session',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'listDatasetRevisions',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/datasets/{resource_id}/revisions',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'listDatasets',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/datasets',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'listFactories',
    method: 'GET',
    path: '/api/v1/organizations/{organization_id}/factories',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'listOrganizations',
    method: 'GET',
    path: '/api/v1/organizations',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'listScientificTasks',
    method: 'GET',
    path: '/api/v1/scientific-tasks',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'login',
    method: 'POST',
    path: '/api/v1/auth/login',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'logout',
    method: 'POST',
    path: '/api/v1/auth/logout',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'recordOperationalReview',
    method: 'POST',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/integrated-decisions/{resource_id}/review',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'submitJob',
    method: 'POST',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/jobs',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
  {
    operationId: 'uploadDataset',
    method: 'POST',
    path: '/api/v1/organizations/{organization_id}/factories/{factory_id}/datasets',
    defaultScopeStatus: 'IMPLEMENTED_AND_VERIFIED',
    isolatedIntakeStatus: 'IMPLEMENTED_AND_VERIFIED',
    reason: null,
  },
] as const;

export function getOperationAvailability(operationId: string): OperationAvailabilityEntry | undefined {
  return OPERATION_AVAILABILITY.find((entry) => entry.operationId === operationId);
}
