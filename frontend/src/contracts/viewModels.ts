/**
 * Typed frontend view models honoring provisional BE-WP02-A contracts.
 * - Preserves exact decimal strings for monetary and quantitative values.
 * - Keeps opaque job_id separate from nullable result_id (linkage pending).
 * - Distinguishes issued vs flagged_drift vs abstained (predictedValue === null).
 * - Separates indicative financial valuation from observed/realized savings.
 * - Separates human operational review from industrial actuation.
 */

export type SectorId = 'textile' | 'iron' | 'food_beverage';

export type CapabilityClassification =
  | 'preview_only'
  | 'contract_supported_provisional'
  | 'unavailable';

export type QualificationLevel = 'synthetic_demo_unqualified';

export type PredictionRowStatus = 'issued' | 'flagged_drift' | 'abstained';

export type ScientificEngineCode = 'ML' | 'BA' | 'OR' | 'CEI';

export interface DecimalMoney {
  readonly amount: string;
  readonly currency: string;
  readonly valuationOrigin: 'indicative_only';
}

export interface OrganizationViewModel {
  readonly organizationId: string;
  readonly nameEn: string;
  readonly nameAr: string;
  readonly mode: 'synthetic_demo';
}

export interface FactorySummaryViewModel {
  readonly factoryId: string;
  readonly organizationId: string;
  readonly nameEn: string;
  readonly nameAr: string;
  readonly sector: SectorId;
  readonly processLabelEn: string;
  readonly processLabelAr: string;
  readonly outputTonnes: string;
  readonly predictedWasteKg: string;
  readonly utilizationPct: number;
  readonly readinessRatio: string;
  readonly status: 'active' | 'pending_readiness';
}

export interface TrendPointViewModel {
  readonly periodLabel: string;
  readonly baselineValue: string;
  readonly predictedValue: string;
}

export interface PredictionSampleViewModel {
  readonly observationId: string;
  readonly rowPosition: number;
  readonly predictedValue: string | null;
  readonly unit: string;
  readonly status: PredictionRowStatus;
  readonly rejectionReasonEn: string | null;
  readonly rejectionReasonAr: string | null;
}

export interface RecentExecutionViewModel {
  readonly opaqueJobId: string;
  readonly resultId: string | null;
  readonly timestampLabel: string;
  readonly taskEn: string;
  readonly taskAr: string;
  readonly engine: ScientificEngineCode;
  readonly outputSummaryEn: string;
  readonly outputSummaryAr: string;
  readonly status: 'completed' | 'recommended' | 'abstained' | 'pending_linkage';
  readonly qualification: QualificationLevel;
}

export interface ExecutiveOverviewViewModel {
  readonly organization: OrganizationViewModel;
  readonly activeFactory: FactorySummaryViewModel;
  readonly qualification: QualificationLevel;
  readonly kpis: {
    readonly predictedWaste: {
      readonly value: string;
      readonly baselineValue: string;
      readonly deltaValue: string;
      readonly deltaPct: string;
      readonly unit: string;
    };
    readonly indicativeValue: {
      readonly projectedCost: DecimalMoney;
      readonly baselineCost: DecimalMoney;
      readonly avoidedCost: DecimalMoney;
      readonly approvedUnitRate: DecimalMoney;
      readonly deltaPct: string;
    };
    readonly hypotheticalMakespan: {
      readonly value: string;
      readonly baselineValue: string;
      readonly deltaValue: string;
      readonly deltaPct: string;
      readonly unit: string;
      readonly solverStanding: 'feasible_illustrative';
    };
    readonly pendingDecisions: {
      readonly count: number;
      readonly approvalRequired: true;
      readonly automaticActuation: false;
    };
  };
  readonly wasteTrend: readonly TrendPointViewModel[];
  readonly costTrend: readonly TrendPointViewModel[];
  readonly factories: readonly FactorySummaryViewModel[];
  readonly recentExecutions: readonly RecentExecutionViewModel[];
  readonly predictionSamples: readonly PredictionSampleViewModel[];
  readonly cursorPagination: {
    readonly limit: 100;
    readonly nextCursor: string | null;
  };
}
