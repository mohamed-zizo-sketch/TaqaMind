import type {
  ExecutiveOverviewViewModel,
  FactorySummaryViewModel,
  OrganizationViewModel,
} from '@/contracts/viewModels';

/**
 * Single internally consistent synthetic fixture shared across FE-WP01 demo views.
 * - Zero invented observed savings or live plant telemetry.
 * - Arithmetic consistency:
 *   Baseline knitting waste: 497.0 kg * EGP 50.00/kg = EGP 24,850.00
 *   Predicted integrated waste: 372.0 kg * EGP 50.00/kg = EGP 18,600.00 (indicative delta -125.0 kg / -25.2%, -EGP 6,250.00 / -25.2%)
 *   Hypothetical makespan: 48.0 h -> 46.0 h (-2.0 h / -4.2%)
 * - Includes an explicit abstained prediction row with predictedValue === null (never 0).
 * - Preserves opaque job_id separate from result_id (null pending authoritative linkage contract).
 */

export const DEMO_ORGANIZATIONS: readonly OrganizationViewModel[] = [
  {
    organizationId: '00000000-0000-4000-8000-000000000101',
    nameEn: 'Al Nour Industrial Group (Demo)',
    nameAr: 'مجموعة النور الصناعية (تجريبي)',
    mode: 'synthetic_demo',
  },
];

export const DEMO_FACTORIES: readonly FactorySummaryViewModel[] = [
  {
    factoryId: '00000000-0000-4000-8000-000000000201',
    organizationId: '00000000-0000-4000-8000-000000000101',
    nameEn: 'El Nour Knitting Plant (Demo)',
    nameAr: 'مصنع النور للتريكو (تجريبي)',
    sector: 'textile',
    processLabelEn: 'Knitting',
    processLabelAr: 'التريكو',
    outputTonnes: '18.4',
    predictedWasteKg: '372.0',
    utilizationPct: 95,
    readinessRatio: '4 / 4',
    status: 'active',
  },
  {
    factoryId: '00000000-0000-4000-8000-000000000202',
    organizationId: '00000000-0000-4000-8000-000000000101',
    nameEn: 'Delta Weaving Plant (Demo)',
    nameAr: 'مصنع الدلتا للنسيج (تجريبي)',
    sector: 'textile',
    processLabelEn: 'Weaving',
    processLabelAr: 'النسيج',
    outputTonnes: '21.9',
    predictedWasteKg: '431.0',
    utilizationPct: 88,
    readinessRatio: '3 / 4',
    status: 'active',
  },
  {
    factoryId: '00000000-0000-4000-8000-000000000203',
    organizationId: '00000000-0000-4000-8000-000000000101',
    nameEn: 'Helwan EAF Unit (Demo)',
    nameAr: 'وحدة القوس الكهربائي — حلوان (تجريبي)',
    sector: 'iron',
    processLabelEn: 'Electric Arc Furnace',
    processLabelAr: 'فرن القوس الكهربائي',
    outputTonnes: '42.6',
    predictedWasteKg: '548.0',
    utilizationPct: 91,
    readinessRatio: '3 / 4',
    status: 'active',
  },
  {
    factoryId: '00000000-0000-4000-8000-000000000204',
    organizationId: '00000000-0000-4000-8000-000000000101',
    nameEn: 'Nile Beverage Bottling (Demo)',
    nameAr: 'مصنع النيل لتعبئة المشروبات (تجريبي)',
    sector: 'food_beverage',
    processLabelEn: 'Bottling & Thermal',
    processLabelAr: 'التعبئة والمعالجة الحرارية',
    outputTonnes: '14.2',
    predictedWasteKg: '186.0',
    utilizationPct: 84,
    readinessRatio: '2 / 4',
    status: 'pending_readiness',
  },
];

export function buildExecutiveOverviewFixture(factoryId?: string): ExecutiveOverviewViewModel {
  const organization = DEMO_ORGANIZATIONS[0]!;
  const activeFactory =
    DEMO_FACTORIES.find((f) => f.factoryId === factoryId) ?? DEMO_FACTORIES[0]!;

  return {
    organization,
    activeFactory,
    qualification: 'synthetic_demo_unqualified',
    kpis: {
      predictedWaste: {
        value: '372.0',
        baselineValue: '497.0',
        deltaValue: '-125.0',
        deltaPct: '-25.2%',
        unit: 'kg',
      },
      indicativeValue: {
        projectedCost: {
          amount: '18600.00',
          currency: 'EGP',
          valuationOrigin: 'indicative_only',
        },
        baselineCost: {
          amount: '24850.00',
          currency: 'EGP',
          valuationOrigin: 'indicative_only',
        },
        avoidedCost: {
          amount: '6250.00',
          currency: 'EGP',
          valuationOrigin: 'indicative_only',
        },
        approvedUnitRate: {
          amount: '50.00',
          currency: 'EGP',
          valuationOrigin: 'indicative_only',
        },
        deltaPct: '-25.2%',
      },
      hypotheticalMakespan: {
        value: '46.0',
        baselineValue: '48.0',
        deltaValue: '-2.0',
        deltaPct: '-4.2%',
        unit: 'h',
        solverStanding: 'feasible_illustrative',
      },
      pendingDecisions: {
        count: 4,
        approvalRequired: true,
        automaticActuation: false,
      },
    },
    wasteTrend: [
      { periodLabel: 'W1', baselineValue: '536.0', predictedValue: '470.0' },
      { periodLabel: 'W2', baselineValue: '532.0', predictedValue: '440.0' },
      { periodLabel: 'W3', baselineValue: '510.0', predictedValue: '434.0' },
      { periodLabel: 'W4', baselineValue: '514.0', predictedValue: '418.0' },
      { periodLabel: 'W5', baselineValue: '498.0', predictedValue: '396.0' },
      { periodLabel: 'W6', baselineValue: '488.0', predictedValue: '384.0' },
      { periodLabel: 'W7', baselineValue: '494.0', predictedValue: '378.0' },
      { periodLabel: 'W8', baselineValue: '497.0', predictedValue: '372.0' },
    ],
    costTrend: [
      { periodLabel: 'W1', baselineValue: '26800.00', predictedValue: '23500.00' },
      { periodLabel: 'W2', baselineValue: '26600.00', predictedValue: '22000.00' },
      { periodLabel: 'W3', baselineValue: '25500.00', predictedValue: '21700.00' },
      { periodLabel: 'W4', baselineValue: '25700.00', predictedValue: '20900.00' },
      { periodLabel: 'W5', baselineValue: '24900.00', predictedValue: '19800.00' },
      { periodLabel: 'W6', baselineValue: '24400.00', predictedValue: '19200.00' },
      { periodLabel: 'W7', baselineValue: '24700.00', predictedValue: '18900.00' },
      { periodLabel: 'W8', baselineValue: '24850.00', predictedValue: '18600.00' },
    ],
    factories: DEMO_FACTORIES,
    recentExecutions: [
      {
        opaqueJobId: 'job_demo_00001042',
        resultId: null,
        timestampLabel: '2026-01-28 10:24 UTC',
        taskEn: 'Knitting Waste Prediction',
        taskAr: 'التنبؤ بهدر التريكو',
        engine: 'ML',
        outputSummaryEn: '372.0 kg vs. 497.0 kg baseline',
        outputSummaryAr: '372.0 kg مقابل 497.0 kg خط الأساس',
        status: 'completed',
        qualification: 'synthetic_demo_unqualified',
      },
      {
        opaqueJobId: 'job_demo_00001041',
        resultId: null,
        timestampLabel: '2026-01-28 09:55 UTC',
        taskEn: 'Indicative Unit-Cost Valuation',
        taskAr: 'التقييم الاقتصادي الاسترشادي للوحدة',
        engine: 'BA',
        outputSummaryEn: 'EGP 18,600.00 vs. EGP 24,850.00 (indicative)',
        outputSummaryAr: 'EGP 18,600.00 مقابل EGP 24,850.00 (استرشادي)',
        status: 'completed',
        qualification: 'synthetic_demo_unqualified',
      },
      {
        opaqueJobId: 'job_demo_00001040',
        resultId: null,
        timestampLabel: '2026-01-27 16:32 UTC',
        taskEn: 'Production Scheduling (OR Feasible)',
        taskAr: 'جدولة الإنتاج (حل ممكن)',
        engine: 'OR',
        outputSummaryEn: '46.0 h makespan vs. 48.0 h baseline',
        outputSummaryAr: 'مدة 46.0 h مقابل 48.0 h خط الأساس',
        status: 'completed',
        qualification: 'synthetic_demo_unqualified',
      },
      {
        opaqueJobId: 'job_demo_00001039',
        resultId: null,
        timestampLabel: '2026-01-27 15:10 UTC',
        taskEn: 'Out-of-Envelope Batch Screening',
        taskAr: 'فحص دفعة خارج نطاق الموثوقية',
        engine: 'ML',
        outputSummaryEn: 'Abstained (value null — not zero)',
        outputSummaryAr: 'امتنع عن التنبؤ (القيمة فارغة وليست صفرًا)',
        status: 'abstained',
        qualification: 'synthetic_demo_unqualified',
      },
      {
        opaqueJobId: 'job_demo_00001038',
        resultId: null,
        timestampLabel: '2026-01-27 14:05 UTC',
        taskEn: 'Integrated Decision Proposal (CEI)',
        taskAr: 'مقترح القرار المتكامل (CEI)',
        engine: 'CEI',
        outputSummaryEn: 'Pending human review — no actuation',
        outputSummaryAr: 'بانتظار المراجعة البشرية — دون تشغيل آلي',
        status: 'recommended',
        qualification: 'synthetic_demo_unqualified',
      },
    ],
    predictionSamples: [
      {
        observationId: 'obs_demo_batch_001',
        rowPosition: 0,
        predictedValue: '372.0',
        unit: 'kg',
        status: 'issued',
        rejectionReasonEn: null,
        rejectionReasonAr: null,
      },
      {
        observationId: 'obs_demo_batch_002',
        rowPosition: 1,
        predictedValue: '401.5',
        unit: 'kg',
        status: 'flagged_drift',
        rejectionReasonEn: null,
        rejectionReasonAr: null,
      },
      {
        observationId: 'obs_demo_batch_003',
        rowPosition: 2,
        predictedValue: null,
        unit: 'kg',
        status: 'abstained',
        rejectionReasonEn: 'Missing required moisture reading beyond safe imputation threshold.',
        rejectionReasonAr: 'قراءة الرطوبة الإلزامية مفقودة وتتجاوز حد التعويض الآمن.',
      },
    ],
    cursorPagination: {
      limit: 100,
      nextCursor: 'opaque_cursor_demo_page_2',
    },
  };
}
