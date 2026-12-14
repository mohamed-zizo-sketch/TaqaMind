import type { SectorId } from '@/contracts/viewModels';

export interface SectorCatalogEntry {
  readonly id: SectorId;
  readonly titleEn: string;
  readonly titleAr: string;
  readonly eyebrowEn: string;
  readonly eyebrowAr: string;
  readonly heroHeadlineEn: string;
  readonly heroHighlightEn: string;
  readonly heroHeadlineAr: string;
  readonly heroHighlightAr: string;
  readonly taglineEn: string;
  readonly taglineAr: string;
  readonly descriptionEn: string;
  readonly descriptionAr: string;
  readonly poster: string;
  readonly videoSrc: string;
  readonly silentVideoSrc: string;
  readonly logicalMasterName: string;
  readonly defaultFactoryId: string;
  readonly tasksEn: readonly string[];
  readonly tasksAr: readonly string[];
}

export const BRAND_MEDIA = {
  videoSrc: '/media/videos/brand-720p.mp4',
  silentVideoSrc: '/media/videos/brand-720p-silent.mp4',
  poster: '/media/posters/brand.webp',
  logicalMasterName: 'taqamind-brand-master.mp4',
} as const;

export const SECTOR_CATALOG: readonly SectorCatalogEntry[] = [
  {
    id: 'iron',
    titleEn: 'Iron & Steel',
    titleAr: 'الحديد والصلب',
    eyebrowEn: 'IRON & STEEL INTELLIGENCE',
    eyebrowAr: 'ذكاء صناعة الحديد والصلب',
    heroHeadlineEn: 'Precision in',
    heroHighlightEn: 'Every Heat.',
    heroHeadlineAr: 'دقة علمية في',
    heroHighlightAr: 'كل صهرة.',
    taglineEn: 'From raw materials to higher value and efficiency.',
    taglineAr: 'من المواد الخام إلى قيمة أعلى وكفاءة تشغيلية.',
    descriptionEn:
      'Electric Arc Furnace energy, scrap waste forecasting, alloy economics, and continuous casting schedules.',
    descriptionAr:
      'التنبؤ بطاقة أفران القوس الكهربائي وهدر الخردة واقتصاديات السبائك وجدولة الصب المستمر.',
    poster: '/media/posters/iron.webp',
    videoSrc: '/media/videos/iron-720p.mp4',
    silentVideoSrc: '/media/videos/iron-720p-silent.mp4',
    logicalMasterName: 'iron-master.mp4',
    defaultFactoryId: '00000000-0000-4000-8000-000000000203',
    tasksEn: ['EAF Scrap Waste Prediction', 'Alloy Unit Cost Valuation', 'Casting Sequence Scheduling'],
    tasksAr: ['التنبؤ بهدر خردة القوس الكهربائي', 'تقييم تكلفة السبائك الاسترشادي', 'جدولة تسلسل الصب'],
  },
  {
    id: 'food_beverage',
    titleEn: 'Food & Beverage',
    titleAr: 'الأغذية والمشروبات',
    eyebrowEn: 'FOOD & BEVERAGE INTELLIGENCE',
    eyebrowAr: 'ذكاء الأغذية والمشروبات',
    heroHeadlineEn: 'Consistency in',
    heroHighlightEn: 'Every Batch.',
    heroHeadlineAr: 'اتساق وجودة في',
    heroHighlightAr: 'كل دفعة.',
    taglineEn: 'Data-driven production, quality and resource optimization.',
    taglineAr: 'إنتاج مدفوع بالبيانات وتحسين الجودة والموارد.',
    descriptionEn:
      'Thermal line yield forecasting, bottling spoilage reduction, cold-chain cost valuation, and changeover scheduling.',
    descriptionAr:
      'التنبؤ بعائد الخطوط الحرارية وتقليل فاقد التعبئة والتقييم الاقتصادي وجدولة تبديل المنتجات.',
    poster: '/media/posters/food-beverage.webp',
    videoSrc: '/media/videos/food-beverage-720p.mp4',
    silentVideoSrc: '/media/videos/food-beverage-720p-silent.mp4',
    logicalMasterName: 'food-beverage-master.mp4',
    defaultFactoryId: '00000000-0000-4000-8000-000000000204',
    tasksEn: ['Bottling Line Yield Prediction', 'Thermal Energy Cost Impact', 'Changeover Optimization'],
    tasksAr: ['التنبؤ بعائد خط التعبئة', 'الأثر الاقتصادي للطاقة الحرارية', 'تحسين أوقات التبديل'],
  },
  {
    id: 'textile',
    titleEn: 'Textile Manufacturing',
    titleAr: 'صناعة الغزل والنسيج',
    eyebrowEn: 'TEXTILE INTELLIGENCE',
    eyebrowAr: 'ذكاء صناعة النسيج',
    heroHeadlineEn: 'Intelligence in',
    heroHighlightEn: 'Every Thread.',
    heroHeadlineAr: 'ذكاء صناعي في',
    heroHighlightAr: 'كل خيط.',
    taglineEn: 'Smarter production, higher quality and lower waste.',
    taglineAr: 'إنتاج أذكى وجودة أعلى وهدر أقل.',
    descriptionEn:
      'Knitting waste forecasting, dyeing batch readiness, indicative EGP cost valuation, and multi-stage loom scheduling.',
    descriptionAr:
      'التنبؤ بهدر التريكو وجاهزية دفعات الصباغة والتقييم المالي الاسترشادي وجدولة مراحل النسيج.',
    poster: '/media/posters/textile.webp',
    videoSrc: '/media/videos/textile-720p.mp4',
    silentVideoSrc: '/media/videos/textile-720p-silent.mp4',
    logicalMasterName: 'textile-master.mp4',
    defaultFactoryId: '00000000-0000-4000-8000-000000000201',
    tasksEn: ['Knitting Waste Prediction', 'Indicative Unit-Cost Valuation', 'Multi-Stage Loom Scheduling'],
    tasksAr: ['التنبؤ بهدر التريكو', 'التقييم الاقتصادي الاسترشادي', 'جدولة مراحل الإنتاج'],
  },
] as const;

export function getSectorById(sectorId: string | undefined): SectorCatalogEntry {
  const found = SECTOR_CATALOG.find((s) => s.id === sectorId);
  return found ?? SECTOR_CATALOG[2]!;
}

/* ==================== DATA WORKSPACE FIXTURES ==================== */

export interface DemoDatasetRecord {
  readonly datasetId: string;
  readonly name: string;
  readonly factoryNameEn: string;
  readonly factoryNameAr: string;
  readonly sector: SectorId;
  readonly type: 'Production' | 'Process' | 'Energy' | 'Quality' | 'Materials';
  readonly revision: string;
  readonly rows: number;
  readonly mappedColumns: number;
  readonly totalColumns: number;
  readonly mappingStatus: 'Mapped' | 'Partial';
  readonly readinessStatus: 'Ready' | 'Pending';
  readonly updatedLabel: string;
}

export const DEMO_DATASETS: readonly DemoDatasetRecord[] = [
  {
    datasetId: 'ds_demo_001',
    name: 'Production_Batches_Q4',
    factoryNameEn: 'El Nour Knitting Plant (Demo)',
    factoryNameAr: 'مصنع النور للتريكو (تجريبي)',
    sector: 'textile',
    type: 'Production',
    revision: 'v1.3',
    rows: 128640,
    mappedColumns: 14,
    totalColumns: 14,
    mappingStatus: 'Mapped',
    readinessStatus: 'Ready',
    updatedLabel: '2026-01-28 10:24',
  },
  {
    datasetId: 'ds_demo_002',
    name: 'Dyeing_Inputs',
    factoryNameEn: 'Delta Weaving Plant (Demo)',
    factoryNameAr: 'مصنع الدلتا للنسيج (تجريبي)',
    sector: 'textile',
    type: 'Process',
    revision: 'v1.0',
    rows: 42317,
    mappedColumns: 11,
    totalColumns: 11,
    mappingStatus: 'Mapped',
    readinessStatus: 'Ready',
    updatedLabel: '2026-01-28 09:12',
  },
  {
    datasetId: 'ds_demo_003',
    name: 'Energy_Consumption',
    factoryNameEn: 'Helwan EAF Unit (Demo)',
    factoryNameAr: 'وحدة القوس الكهربائي — حلوان (تجريبي)',
    sector: 'iron',
    type: 'Energy',
    revision: 'v2.1',
    rows: 87905,
    mappedColumns: 12,
    totalColumns: 12,
    mappingStatus: 'Mapped',
    readinessStatus: 'Ready',
    updatedLabel: '2026-01-27 16:40',
  },
  {
    datasetId: 'ds_demo_004',
    name: 'Quality_Inspection',
    factoryNameEn: 'Nile Beverage Bottling (Demo)',
    factoryNameAr: 'مصنع النيل لتعبئة المشروبات (تجريبي)',
    sector: 'food_beverage',
    type: 'Quality',
    revision: 'v1.2',
    rows: 56789,
    mappedColumns: 8,
    totalColumns: 10,
    mappingStatus: 'Partial',
    readinessStatus: 'Pending',
    updatedLabel: '2026-01-27 11:05',
  },
  {
    datasetId: 'ds_demo_005',
    name: 'Raw_Materials_Receipts',
    factoryNameEn: 'El Nour Knitting Plant (Demo)',
    factoryNameAr: 'مصنع النور للتريكو (تجريبي)',
    sector: 'textile',
    type: 'Materials',
    revision: 'v1.0',
    rows: 23458,
    mappedColumns: 9,
    totalColumns: 9,
    mappingStatus: 'Mapped',
    readinessStatus: 'Ready',
    updatedLabel: '2026-01-26 14:20',
  },
] as const;

export const DEMO_DATASET_PREVIEW_ROWS = [
  { batch_id: 'B-100234', production_date: '2026-01-28', product_type: 'Cotton', fabric_weight_gsm: '180', dye_color: 'Navy', dye_conc_pct: '2.50', temperature_c: '60.0', duration_min: '45' },
  { batch_id: 'B-100235', production_date: '2026-01-28', product_type: 'Cotton', fabric_weight_gsm: '200', dye_color: 'Burgundy', dye_conc_pct: '2.75', temperature_c: '62.0', duration_min: '46' },
  { batch_id: 'B-100236', production_date: '2026-01-28', product_type: 'Polyester', fabric_weight_gsm: '150', dye_color: 'Black', dye_conc_pct: '2.20', temperature_c: '58.0', duration_min: '40' },
  { batch_id: 'B-100237', production_date: '2026-01-28', product_type: 'Blended', fabric_weight_gsm: '170', dye_color: 'Olive', dye_conc_pct: '2.60', temperature_c: '61.0', duration_min: '44' },
  { batch_id: 'B-100238', production_date: '2026-01-28', product_type: 'Cotton', fabric_weight_gsm: '180', dye_color: 'Gray', dye_conc_pct: '2.40', temperature_c: '60.0', duration_min: '45' },
  { batch_id: 'B-100239', production_date: '2026-01-27', product_type: 'Cotton', fabric_weight_gsm: '195', dye_color: 'Charcoal', dye_conc_pct: '2.65', temperature_c: '61.5', duration_min: '47' },
] as const;

export const DEMO_COLUMN_MAPPINGS = [
  { sourceColumn: 'batch_id', canonicalField: 'observation_id', dataType: 'string', unit: '—', required: true, status: 'Approved' },
  { sourceColumn: 'production_date', canonicalField: 'event_timestamp', dataType: 'date', unit: 'ISO-8601', required: true, status: 'Approved' },
  { sourceColumn: 'fabric_weight_gsm', canonicalField: 'areal_density', dataType: 'decimal', unit: 'g/m²', required: true, status: 'Approved' },
  { sourceColumn: 'dye_conc_pct', canonicalField: 'reagent_concentration', dataType: 'decimal', unit: '%', required: true, status: 'Approved' },
  { sourceColumn: 'temperature_c', canonicalField: 'process_temperature', dataType: 'decimal', unit: '°C', required: true, status: 'Approved' },
  { sourceColumn: 'duration_min', canonicalField: 'cycle_duration', dataType: 'decimal', unit: 'min', required: true, status: 'Approved' },
] as const;

/* ==================== ML STUDIO FIXTURES ==================== */

export interface DemoMlModelRecord {
  readonly modelId: string;
  readonly name: string;
  readonly task: string;
  readonly version: string;
  readonly algorithm: string;
  readonly maeKg: string;
  readonly rmseKg: string;
  readonly r2: string;
  readonly evidenceStatus: 'Demo Evidence';
  readonly createdLabel: string;
  readonly notesEn: string;
  readonly notesAr: string;
}

export const DEMO_ML_MODELS: readonly DemoMlModelRecord[] = [
  {
    modelId: 'mdl_demo_rf_13',
    name: 'RF_KnittingWaste',
    task: 'Knitting Waste Prediction',
    version: 'v1.3',
    algorithm: 'Random Forest (Demo)',
    maeKg: '4.87',
    rmseKg: '6.12',
    r2: '0.884',
    evidenceStatus: 'Demo Evidence',
    createdLabel: '2026-01-28 10:24',
    notesEn: 'Synthetic demo — not industrially qualified for production.',
    notesAr: 'عرض اصطناعي — غير مؤهل صناعيًا للإنتاج.',
  },
  {
    modelId: 'mdl_demo_xgb_12',
    name: 'XGB_KnittingWaste',
    task: 'Knitting Waste Prediction',
    version: 'v1.2',
    algorithm: 'XGBoost (Demo)',
    maeKg: '5.21',
    rmseKg: '6.58',
    r2: '0.867',
    evidenceStatus: 'Demo Evidence',
    createdLabel: '2026-01-27 16:40',
    notesEn: 'Synthetic demo — comparative gradient boosting run.',
    notesAr: 'عرض اصطناعي — نموذج مقارنة.',
  },
  {
    modelId: 'mdl_demo_svr_11',
    name: 'SVR_KnittingWaste',
    task: 'Knitting Waste Prediction',
    version: 'v1.1',
    algorithm: 'SVR (Demo)',
    maeKg: '7.36',
    rmseKg: '9.04',
    r2: '0.791',
    evidenceStatus: 'Demo Evidence',
    createdLabel: '2026-01-27 11:05',
    notesEn: 'Synthetic demo — kernel baseline.',
    notesAr: 'عرض اصطناعي — خط أساس مرجعي.',
  },
  {
    modelId: 'mdl_demo_lr_10',
    name: 'LR_KnittingWaste',
    task: 'Knitting Waste Prediction',
    version: 'v1.0',
    algorithm: 'Linear Regression (Demo)',
    maeKg: '10.42',
    rmseKg: '12.90',
    r2: '0.642',
    evidenceStatus: 'Demo Evidence',
    createdLabel: '2026-01-26 14:32',
    notesEn: 'Synthetic demo — linear reference model.',
    notesAr: 'عرض اصطناعي — نموذج خطي مرجعي.',
  },
] as const;

/* ==================== BUSINESS ANALYTICS FIXTURES ==================== */
/* Exact consistency: 497.0 kg * 50.00 = 24,850.00 EGP; 372.0 kg * 50.00 = 18,600.00 EGP; avoided = 6,250.00 EGP (-25.2%) */

export const DEMO_BA_BREAKDOWN = [
  { categoryEn: 'Knitting Waste', categoryAr: 'هدر التريكو', costEgp: 12500, pct: '50.3%' },
  { categoryEn: 'Dyeing Waste', categoryAr: 'هدر الصباغة', costEgp: 5200, pct: '20.9%' },
  { categoryEn: 'Finishing Waste', categoryAr: 'هدر التجهيز', costEgp: 3750, pct: '15.1%' },
  { categoryEn: 'Cutting Waste', categoryAr: 'هدر القص', costEgp: 2150, pct: '8.7%' },
  { categoryEn: 'Other Waste', categoryAr: 'هدر أخرى', costEgp: 1250, pct: '5.0%' },
] as const;

export const DEMO_BA_SCENARIOS = [
  {
    id: 'baseline',
    nameEn: 'Baseline (Current Plan)',
    nameAr: 'خط الأساس (الخطة الحالية)',
    wasteKg: '497.0',
    costEgp: '24,850.00',
    deltaLabel: '—',
    unitRate: '50.00',
  },
  {
    id: 'hypothetical',
    nameEn: 'Hypothetical (Integrated Plan)',
    nameAr: 'الخطة الافتراضية المتكاملة',
    wasteKg: '372.0',
    costEgp: '18,600.00',
    deltaLabel: '-EGP 6,250.00 (-25.2%)',
    unitRate: '50.00',
  },
] as const;

/* ==================== OPERATIONS RESEARCH FIXTURES ==================== */

export interface DemoGanttBlock {
  readonly jobCode: string;
  readonly machineIndex: 0 | 1 | 2;
  readonly startHour: number;
  readonly durationHours: number;
  readonly jobType: 'A' | 'B';
  readonly batchRef: string;
}

export interface DemoOrScenario {
  readonly id: string;
  readonly nameEn: string;
  readonly nameAr: string;
  readonly descriptionEn: string;
  readonly descriptionAr: string;
  readonly makespanHours: string;
  readonly idleHours: string;
  readonly solverStatus: 'Feasible' | 'Optimal (Illustrative)';
  readonly relativeChange: string;
  readonly blocks: readonly DemoGanttBlock[];
}

export const DEMO_OR_MACHINES = [
  { id: 'M1', nameEn: 'Machine M1 (Knitting)', nameAr: 'الماكينة M1 (التريكو)' },
  { id: 'M2', nameEn: 'Machine M2 (Dyeing)', nameAr: 'الماكينة M2 (الصباغة)' },
  { id: 'M3', nameEn: 'Machine M3 (Finishing)', nameAr: 'الماكينة M3 (التجهيز)' },
] as const;

export const DEMO_OR_SCENARIOS: readonly DemoOrScenario[] = [
  {
    id: 'S1',
    nameEn: 'S1 — Hypothetical (Feasible Optimal)',
    nameAr: 'S1 — سيناريو افتراضي (أمثل ممكن)',
    descriptionEn: 'OR-optimized multi-stage schedule (illustrative demo).',
    descriptionAr: 'جدولة محسّنة متعددة المراحل (توضيحي).',
    makespanHours: '16.0',
    idleHours: '2.0',
    solverStatus: 'Feasible',
    relativeChange: 'Baseline',
    blocks: [
      { jobCode: 'J1', machineIndex: 0, startHour: 0, durationHours: 4.0, jobType: 'A', batchRef: 'B-100234' },
      { jobCode: 'J4', machineIndex: 0, startHour: 4.0, durationHours: 4.0, jobType: 'B', batchRef: 'B-100237' },
      { jobCode: 'J2', machineIndex: 1, startHour: 2.0, durationHours: 3.0, jobType: 'B', batchRef: 'B-100235' },
      { jobCode: 'J5', machineIndex: 1, startHour: 6.0, durationHours: 5.0, jobType: 'A', batchRef: 'B-100238' },
      { jobCode: 'J3', machineIndex: 2, startHour: 5.0, durationHours: 4.0, jobType: 'A', batchRef: 'B-100236' },
      { jobCode: 'J6', machineIndex: 2, startHour: 11.0, durationHours: 5.0, jobType: 'B', batchRef: 'B-100239' },
    ],
  },
  {
    id: 'S2',
    nameEn: 'S2 — Alternative (Priority J5)',
    nameAr: 'S2 — بديل (أولوية للمهمة J5)',
    descriptionEn: 'Prioritize urgent dyeing batch J5 (illustrative demo).',
    descriptionAr: 'منح أولوية لدفعة الصباغة J5 (توضيحي).',
    makespanHours: '17.5',
    idleHours: '3.0',
    solverStatus: 'Feasible',
    relativeChange: '+9.4%',
    blocks: [
      { jobCode: 'J1', machineIndex: 0, startHour: 0, durationHours: 4.0, jobType: 'A', batchRef: 'B-100234' },
      { jobCode: 'J4', machineIndex: 0, startHour: 5.0, durationHours: 4.0, jobType: 'B', batchRef: 'B-100237' },
      { jobCode: 'J5', machineIndex: 1, startHour: 2.0, durationHours: 5.0, jobType: 'A', batchRef: 'B-100238' },
      { jobCode: 'J2', machineIndex: 1, startHour: 7.5, durationHours: 3.0, jobType: 'B', batchRef: 'B-100235' },
      { jobCode: 'J3', machineIndex: 2, startHour: 7.0, durationHours: 4.0, jobType: 'A', batchRef: 'B-100236' },
      { jobCode: 'J6', machineIndex: 2, startHour: 12.5, durationHours: 5.0, jobType: 'B', batchRef: 'B-100239' },
    ],
  },
  {
    id: 'S3',
    nameEn: 'S3 — FIFO Heuristic',
    nameAr: 'S3 — جدولة تقليدية (FIFO)',
    descriptionEn: 'Rule-based sequential FIFO schedule (illustrative baseline).',
    descriptionAr: 'جدولة تسلسلية تقليدية للمقارنة التوضيحية.',
    makespanHours: '20.0',
    idleHours: '4.5',
    solverStatus: 'Feasible',
    relativeChange: '+25.0%',
    blocks: [
      { jobCode: 'J1', machineIndex: 0, startHour: 0, durationHours: 4.0, jobType: 'A', batchRef: 'B-100234' },
      { jobCode: 'J4', machineIndex: 0, startHour: 4.5, durationHours: 4.0, jobType: 'B', batchRef: 'B-100237' },
      { jobCode: 'J2', machineIndex: 1, startHour: 4.0, durationHours: 3.0, jobType: 'B', batchRef: 'B-100235' },
      { jobCode: 'J5', machineIndex: 1, startHour: 8.5, durationHours: 5.0, jobType: 'A', batchRef: 'B-100238' },
      { jobCode: 'J3', machineIndex: 2, startHour: 8.0, durationHours: 4.0, jobType: 'A', batchRef: 'B-100236' },
      { jobCode: 'J6', machineIndex: 2, startHour: 15.0, durationHours: 5.0, jobType: 'B', batchRef: 'B-100239' },
    ],
  },
] as const;

export const DEMO_OR_ALLOCATIONS = [
  { resourceEn: 'Circular Knitting Line A', resourceAr: 'خط التريكو الدائري A', allocatedTonnes: '10.6 t', capacityTonnes: '11.0 t', utilization: '96%' },
  { resourceEn: 'Circular Knitting Line B', resourceAr: 'خط التريكو الدائري B', allocatedTonnes: '7.8 t', capacityTonnes: '8.4 t', utilization: '93%' },
  { resourceEn: 'Jet Dyeing Vessel Bank', resourceAr: 'وحدة الصباغة النفاثة', allocatedTonnes: '16.2 t', capacityTonnes: '18.0 t', utilization: '90%' },
  { resourceEn: 'Thermal Finishing Stenter', resourceAr: 'خط التجهيز الحراري', allocatedTonnes: '18.4 t', capacityTonnes: '19.5 t', utilization: '94%' },
] as const;

/* ==================== JOBS WORKSPACE FIXTURES ==================== */

export interface DemoJobItem {
  readonly jobId: string;
  readonly resultId: string | null;
  readonly taskEn: string;
  readonly taskAr: string;
  readonly type: 'Training' | 'Analytics' | 'Optimization' | 'Prediction' | 'Integration';
  readonly engine: 'ML' | 'BA' | 'OR' | 'CEI';
  readonly submittedLabel: string;
  readonly state: 'Queued' | 'Running' | 'Completed' | 'Failed';
  readonly durationLabel: string;
  readonly datasetRef: string;
  readonly failureReasonEn: string | null;
  readonly failureReasonAr: string | null;
  readonly targetRoute: string;
}

export const DEMO_JOBS: readonly DemoJobItem[] = [
  {
    jobId: 'job_demo_00001042',
    resultId: null,
    taskEn: 'Knitting Waste Prediction',
    taskAr: 'التنبؤ بهدر التريكو',
    type: 'Training',
    engine: 'ML',
    submittedLabel: '2026-01-28 10:24',
    state: 'Running',
    durationLabel: '—',
    datasetRef: 'Production_Batches_Q4 (v1.3)',
    failureReasonEn: null,
    failureReasonAr: null,
    targetRoute: '/workspace/ml',
  },
  {
    jobId: 'job_demo_00001041',
    resultId: null,
    taskEn: 'Unit Cost Economic Analysis',
    taskAr: 'التحليل الاقتصادي لتكلفة الوحدة',
    type: 'Analytics',
    engine: 'BA',
    submittedLabel: '2026-01-28 09:55',
    state: 'Completed',
    durationLabel: '18m 24s',
    datasetRef: 'EcoInputs_Textile_Q1 (v1.2)',
    failureReasonEn: null,
    failureReasonAr: null,
    targetRoute: '/workspace/analytics',
  },
  {
    jobId: 'job_demo_00001040',
    resultId: null,
    taskEn: 'Production Scheduling (OR)',
    taskAr: 'جدولة الإنتاج (بحوث العمليات)',
    type: 'Optimization',
    engine: 'OR',
    submittedLabel: '2026-01-27 16:32',
    state: 'Completed',
    durationLabel: '7m 18s',
    datasetRef: 'Production_Batches_Q4 (v1.3)',
    failureReasonEn: null,
    failureReasonAr: null,
    targetRoute: '/workspace/optimization',
  },
  {
    jobId: 'job_demo_00001039',
    resultId: null,
    taskEn: 'Out-of-Envelope Batch Screening',
    taskAr: 'فحص الدفعات خارج نطاق الموثوقية',
    type: 'Prediction',
    engine: 'ML',
    submittedLabel: '2026-01-27 15:10',
    state: 'Completed',
    durationLabel: '2m 41s',
    datasetRef: 'Production_Batches_Q4 (v1.3)',
    failureReasonEn: null,
    failureReasonAr: null,
    targetRoute: '/workspace/ml',
  },
  {
    jobId: 'job_demo_00001038',
    resultId: null,
    taskEn: 'Integrated Decision (CEI)',
    taskAr: 'القرار المتكامل (CEI)',
    type: 'Integration',
    engine: 'CEI',
    submittedLabel: '2026-01-27 14:05',
    state: 'Failed',
    durationLabel: '3m 12s',
    datasetRef: 'Production_Batches_Q4 (v1.3)',
    failureReasonEn: 'Invalid scenario configuration: missing required parameter demand_range (illustrative failure state).',
    failureReasonAr: 'إعداد سيناريو غير صالح: المعامل الإلزامي demand_range مفقود (حالة فشل توضيحية).',
    targetRoute: '/workspace/decisions',
  },
  {
    jobId: 'job_demo_00001037',
    resultId: null,
    taskEn: 'Model Training (Baseline)',
    taskAr: 'تدريب النموذج المرجعي',
    type: 'Training',
    engine: 'ML',
    submittedLabel: '2026-01-27 11:44',
    state: 'Queued',
    durationLabel: '—',
    datasetRef: 'Dyeing_Inputs (v1.0)',
    failureReasonEn: null,
    failureReasonAr: null,
    targetRoute: '/workspace/ml',
  },
] as const;

/* ==================== REPORTS WORKSPACE FIXTURES ==================== */

export interface DemoReportItem {
  readonly reportId: string;
  readonly titleEn: string;
  readonly titleAr: string;
  readonly category: 'Executive' | 'Scientific' | 'Economic' | 'Optimization' | 'Decisions' | 'Evidence';
  readonly revision: string;
  readonly generatedLabel: string;
  readonly status: 'Ready' | 'Review';
  readonly summaryEn: string;
  readonly summaryAr: string;
}

export const DEMO_REPORTS: readonly DemoReportItem[] = [
  {
    reportId: 'EXE-2026-0042',
    titleEn: 'Executive Summary — Production & Cost',
    titleAr: 'الملخص التنفيذي — الإنتاج والتكلفة',
    category: 'Executive',
    revision: 'v1.3',
    generatedLabel: '2026-01-28 10:42',
    status: 'Ready',
    summaryEn: 'Consolidated synthetic executive pack linking ML waste prediction, indicative EGP valuation, and OR scheduling.',
    summaryAr: 'ملخص تنفيذي اصطناعي يربط التنبؤ بالهدر والتقييم الاقتصادي الاسترشادي وجدولة الإنتاج.',
  },
  {
    reportId: 'SCI-2026-0039',
    titleEn: 'Knitting Waste Prediction — Results',
    titleAr: 'نتائج التنبؤ بهدر التريكو',
    category: 'Scientific',
    revision: 'v1.3',
    generatedLabel: '2026-01-28 09:17',
    status: 'Ready',
    summaryEn: 'Hold-out validation metrics (RF MAE 4.87 kg), drift flagging, and explicit abstention record (predicted_value: null).',
    summaryAr: 'مقاييس التحقق العلمي وتنبيهات الانحراف وسجل الامتناع الصريح (القيمة null).',
  },
  {
    reportId: 'ECO-2026-0031',
    titleEn: 'Unit Cost Economic Analysis',
    titleAr: 'التحليل الاقتصادي لتكلفة الوحدة',
    category: 'Economic',
    revision: 'v1.2',
    generatedLabel: '2026-01-27 16:20',
    status: 'Ready',
    summaryEn: 'Indicative EGP 24,850.00 baseline vs. EGP 18,600.00 integrated plan at approved EGP 50.00/kg rate (not realized savings).',
    summaryAr: 'مقارنة تكلفة استرشادية EGP 24,850.00 مقابل EGP 18,600.00 بسعر معتمد EGP 50.00/kg.',
  },
  {
    reportId: 'OPT-2026-0028',
    titleEn: 'Production Scheduling — Optimization',
    titleAr: 'تحسين وجدولة الإنتاج',
    category: 'Optimization',
    revision: 'v1.1',
    generatedLabel: '2026-01-27 14:11',
    status: 'Ready',
    summaryEn: 'Feasible MILP scheduling comparison across scenarios S1 (16.0 h), S2 (17.5 h), and S3 (20.0 h).',
    summaryAr: 'مقارنة جدولة MILP الممكنة عبر السيناريوهات S1 وS2 وS3.',
  },
  {
    reportId: 'CEI-2026-0025',
    titleEn: 'Integrated Decision Report — CEI',
    titleAr: 'تقرير القرار المتكامل — CEI',
    category: 'Decisions',
    revision: 'v1.2',
    generatedLabel: '2026-01-27 11:05',
    status: 'Review',
    summaryEn: 'Pending human executive authorization; zero automatic actuation.',
    summaryAr: 'بانتظار الاعتماد البشري التنفيذي دون أي تشغيل آلي.',
  },
  {
    reportId: 'EVD-2026-0022',
    titleEn: 'Evidence Package — Q4 Batches',
    titleAr: 'حزمة الأدلة — دفعات الربع الرابع',
    category: 'Evidence',
    revision: 'v1.3',
    generatedLabel: '2026-01-26 17:36',
    status: 'Ready',
    summaryEn: 'Dataset revisions, model references, economic input approvals, and provenance manifest.',
    summaryAr: 'إصدارات البيانات ومراجع النماذج واعتمادات المدخلات الاقتصادية وسجل المصدر.',
  },
] as const;

/* ==================== ADMINISTRATION FIXTURES ==================== */

export interface DemoAdminUser {
  readonly id: string;
  readonly initials: string;
  readonly name: string;
  readonly email: string;
  readonly role: 'Administrator' | 'Data Engineer' | 'ML Specialist' | 'OR Analyst' | 'Analyst' | 'Viewer';
  readonly scope: string;
  readonly status: 'Active' | 'Inactive';
  readonly factories: readonly string[];
  readonly permissions: readonly string[];
}

export const DEMO_ADMIN_USERS: readonly DemoAdminUser[] = [
  {
    id: 'usr_demo_01',
    initials: 'DU',
    name: 'Demo User',
    email: 'demo.user@taqamind.ai',
    role: 'Administrator',
    scope: 'Organization (Full)',
    status: 'Active',
    factories: ['El Nour Knitting Plant (Demo)', 'Delta Weaving Plant (Demo)', 'Helwan EAF Unit (Demo)', 'Nile Beverage Bottling (Demo)'],
    permissions: ['View all modules (ML, BA, OR, CEI)', 'Inspect datasets & readiness', 'Review integrated decisions', 'Inspect audit log & sessions'],
  },
  {
    id: 'usr_demo_02',
    initials: 'AM',
    name: 'Ahmed Mansour',
    email: 'ahmed.mansour@taqamind.ai',
    role: 'Data Engineer',
    scope: 'El Nour Knitting Plant',
    status: 'Active',
    factories: ['El Nour Knitting Plant (Demo)', 'Delta Weaving Plant (Demo)'],
    permissions: ['Inspect dataset revisions', 'Review schema & unit mappings', 'Check scientific readiness'],
  },
  {
    id: 'usr_demo_03',
    initials: 'SR',
    name: 'Sara Rizk',
    email: 'sara.rizk@taqamind.ai',
    role: 'ML Specialist',
    scope: 'Textile Sector',
    status: 'Active',
    factories: ['El Nour Knitting Plant (Demo)'],
    permissions: ['Inspect ML model registry', 'Inspect predictions & abstentions', 'Review validation evidence'],
  },
  {
    id: 'usr_demo_04',
    initials: 'MK',
    name: 'Mostafa Khaled',
    email: 'mostafa.khaled@taqamind.ai',
    role: 'OR Analyst',
    scope: 'Textile & Iron',
    status: 'Active',
    factories: ['El Nour Knitting Plant (Demo)', 'Helwan EAF Unit (Demo)'],
    permissions: ['Compare optimization schedules', 'Inspect solver feasibility status'],
  },
  {
    id: 'usr_demo_05',
    initials: 'NE',
    name: 'Nour ElDin',
    email: 'nour.eldin@taqamind.ai',
    role: 'Analyst',
    scope: 'El Nour Knitting Plant',
    status: 'Active',
    factories: ['El Nour Knitting Plant (Demo)'],
    permissions: ['Inspect indicative BA reports', 'Review executive highlights'],
  },
  {
    id: 'usr_demo_06',
    initials: 'OF',
    name: 'Operations Floor',
    email: 'operations@taqamind.ai',
    role: 'Viewer',
    scope: 'Demo Factory (Read Only)',
    status: 'Inactive',
    factories: ['El Nour Knitting Plant (Demo)'],
    permissions: ['Read-only overview & schedules'],
  },
] as const;

export const DEMO_SESSIONS = [
  { id: 'sess_01', device: 'Windows · Chromium (Demo Preview)', location: 'Cairo, EG', signedIn: '2026-01-28 10:24', current: true },
  { id: 'sess_02', device: 'Windows · Edge (Historical Demo)', location: 'Cairo, EG', signedIn: '2026-01-27 14:16', current: false },
] as const;

export const DEMO_AUDIT_LOG = [
  { id: 'aud_01', time: '2026-01-28 10:24', actor: 'demo.user@taqamind.ai', action: 'Inspected Executive Overview (Demo Scope)', outcome: 'Allowed (Preview)' },
  { id: 'aud_02', time: '2026-01-28 09:55', actor: 'ahmed.mansour@taqamind.ai', action: 'Reviewed mapping for Production_Batches_Q4 v1.3', outcome: 'Provisional Contract' },
  { id: 'aud_03', time: '2026-01-27 15:10', actor: 'sara.rizk@taqamind.ai', action: 'Inspected ML abstention record obs_demo_batch_003 (null)', outcome: 'Verified Guard' },
  { id: 'aud_04', time: '2026-01-27 14:05', actor: 'mostafa.khaled@taqamind.ai', action: 'Attempted submitJob (default integration scope)', outcome: 'Blocked (UNAVAILABLE)' },
] as const;
