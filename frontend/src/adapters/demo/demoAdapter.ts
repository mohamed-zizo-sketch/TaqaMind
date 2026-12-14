import { buildExecutiveOverviewFixture, DEMO_FACTORIES, DEMO_ORGANIZATIONS } from '@/adapters/demo/syntheticFixture';
import { OPERATION_AVAILABILITY, PROVISIONAL_CONTRACT_STATUS } from '@/contracts/operationAvailability';
import type {
  ExecutiveOverviewViewModel,
  FactorySummaryViewModel,
  OrganizationViewModel,
} from '@/contracts/viewModels';

/**
 * Isolated synthetic demo adapter.
 * - Executes zero network fetch() calls.
 * - Performs zero client-side scientific calculations.
 * - Never implies production authentication or real RBAC authorization.
 */
export const demoAdapter = {
  contractStatus: PROVISIONAL_CONTRACT_STATUS,

  listOrganizations(): readonly OrganizationViewModel[] {
    return DEMO_ORGANIZATIONS;
  },

  listFactories(): readonly FactorySummaryViewModel[] {
    return DEMO_FACTORIES;
  },

  getExecutiveOverview(factoryId?: string): ExecutiveOverviewViewModel {
    return buildExecutiveOverviewFixture(factoryId);
  },

  listOperationAvailability() {
    return OPERATION_AVAILABILITY;
  },
} as const;
