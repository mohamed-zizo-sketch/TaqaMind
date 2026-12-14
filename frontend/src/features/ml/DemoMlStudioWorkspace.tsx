import { AlertTriangle, BrainCircuit, FlaskConical, Lock, Search } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { demoAdapter } from '@/adapters/demo/demoAdapter';
import { DEMO_ML_MODELS } from '@/adapters/demo/workspaceFixtures';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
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
import { ContractCapabilityBadge } from '@/components/ui/ContractCapabilityBadge';
import { MediaPosterSlot } from '@/components/ui/Media';
import { Select } from '@/components/ui/Select';
import { StatePanel } from '@/components/ui/StatePanel';
import { AbstentionBadge, StatusBadge } from '@/components/ui/StatusBadge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';

export default function DemoMlStudioWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();

  const isAr = locale === 'ar';
  const [activeTab, setActiveTab] = useState('training');
  const [selectedModelId, setSelectedModelId] = useState<string>(DEMO_ML_MODELS[0]!.modelId);
  const [taskChoice, setTaskChoice] = useState('knitting_waste');
  const [algorithmChoice, setAlgorithmChoice] = useState('rf');
  const [query, setQuery] = useState('');

  const selectedModel = DEMO_ML_MODELS.find((m) => m.modelId === selectedModelId) ?? DEMO_ML_MODELS[0]!;
  const overview = demoAdapter.getExecutiveOverview(activeFactory.factoryId);
  const filteredModels = DEMO_ML_MODELS.filter(
    (m) =>
      !query.trim() ||
      m.name.toLowerCase().includes(query.toLowerCase()) ||
      m.algorithm.toLowerCase().includes(query.toLowerCase()),
  );

  // Ordered left-to-right descending MAE for visual clarity matching 08-ml-studio.png
  const chartModels = [...DEMO_ML_MODELS].reverse();
  const maxMae = 12;

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 08-ml-studio.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.ml')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="contract_supported_provisional" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'استوديو التعلم الآلي' : 'Machine Learning Studio'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'استعراض النماذج العلمية ومقارنات التحقق وحالات الامتناع خارج النطاق (NULL).'
                : 'Inspect industrial ML tasks, model comparison evidence, drift flags, and explicit null abstentions.'}
            </p>
          </div>
          <StatusBadge tone="error" label="submitJob: UNAVAILABLE" />
        </div>
      </MediaPosterSlot>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList ariaLabel={isAr ? 'أقسام التعلم الآلي' : 'Machine Learning sections'}>
          <TabsTrigger value="training">{isAr ? 'التدريب والمقارنة' : 'Training'}</TabsTrigger>
          <TabsTrigger value="registry">{isAr ? 'سجل النماذج' : 'Model Registry'}</TabsTrigger>
          <TabsTrigger value="predictions">{isAr ? 'التنبؤات والامتناع' : 'Predictions'}</TabsTrigger>
          <TabsTrigger value="evidence">{isAr ? 'الأدلة العلمية' : 'Scientific Evidence'}</TabsTrigger>
        </TabsList>

        <TabsContent value="training" className="space-y-5">
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            {/* Left Configuration Panel */}
            <Card className="xl:col-span-4">
              <CardHeader>
                <div className="space-y-1">
                  <CardTitle>{isAr ? 'إعداد التدريب (معاينة)' : 'Training Configuration'}</CardTitle>
                  <CardDescription>
                    {isAr ? 'التنفيذ الفعلي مقيد بتوافر submitJob.' : 'Training submission gated until worker authority freeze.'}
                  </CardDescription>
                </div>
                <BrainCircuit className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
              </CardHeader>
              <CardContent className="space-y-4 text-xs">
                <div className="space-y-1.5">
                  <span className="font-medium" style={{ color: 'var(--text-secondary)' }}>
                    {isAr ? '1. المهمة العلمية' : '1. Scientific Task'}
                  </span>
                  <Select
                    value={taskChoice}
                    onValueChange={setTaskChoice}
                    ariaLabel="Scientific task"
                    className="w-full"
                    options={[
                      { value: 'knitting_waste', label: 'Knitting Waste Prediction (kg)' },
                      { value: 'eaf_scrap', label: 'EAF Scrap Waste Prediction (kg)' },
                      { value: 'bottling_yield', label: 'Bottling Line Yield Prediction (%)' },
                    ]}
                  />
                </div>

                <div
                  className="rounded-[var(--radius-btn)] border p-3 space-y-1"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold"><BidiValue mono>Production_Batches_Q4</BidiValue></span>
                    <StatusBadge tone="success" label="Ready" />
                  </div>
                  <div style={{ color: 'var(--text-secondary)' }}>
                    Revision <BidiValue mono>v1.3</BidiValue> · <BidiValue>128,640</BidiValue> rows
                  </div>
                </div>

                <div className="space-y-1.5">
                  <span className="font-medium" style={{ color: 'var(--text-secondary)' }}>
                    {isAr ? '3. الخوارزمية (معاينة)' : '3. Algorithm (Demo)'}
                  </span>
                  <Select
                    value={algorithmChoice}
                    onValueChange={setAlgorithmChoice}
                    ariaLabel="Algorithm"
                    className="w-full"
                    options={[
                      { value: 'rf', label: 'Random Forest (Demo)' },
                      { value: 'xgb', label: 'XGBoost (Demo)' },
                      { value: 'svr', label: 'SVR (Demo)' },
                      { value: 'lr', label: 'Linear Regression (Demo)' },
                    ]}
                  />
                </div>

                <div
                  className="rounded-[var(--radius-btn)] border p-2.5 font-mono text-[11px]"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-secondary)' }}
                >
                  <BidiValue mono>split: 80/20 · n_estimators: 300 · max_depth: 12</BidiValue>
                </div>

                <Button variant="primary" size="md" disabled className="w-full" title="worker_artifact_authority_pending">
                  <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{isAr ? 'تدريب النموذج (غير متاح)' : 'Train model (Unavailable)'}</span>
                </Button>

                <p className="text-[11px] leading-relaxed" style={{ color: 'var(--status-error)' }}>
                  {isAr
                    ? 'التنفيذ غير متاح: submitJob مقفول (worker_artifact_authority_pending).'
                    : 'Execution unavailable: submitJob is UNAVAILABLE (worker_artifact_authority_pending).'}
                </p>
              </CardContent>
            </Card>

            {/* Center SVG Model Comparison Chart matching 08-ml-studio.png */}
            <Card className="xl:col-span-5">
              <CardHeader>
                <div className="space-y-1">
                  <CardTitle>{isAr ? 'مقارنة النماذج (تجريبي)' : 'Model Comparison (Demo)'}</CardTitle>
                  <CardDescription>
                    {isAr ? 'مقارنة توضيحية على بيانات التحقق (MAE الأقل أفضل).' : 'Illustrative hold-out validation comparison (MAE in kg, lower is better).'}
                  </CardDescription>
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div
                  dir="ltr"
                  className="rounded-[var(--radius-btn)] border p-3"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                >
                  <svg viewBox="0 0 420 215" role="img" aria-label="Model validation MAE comparison chart" className="w-full h-auto">
                    <defs>
                      <linearGradient id="ml-bar-crimson" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#e54159" />
                        <stop offset="100%" stopColor="#851b31" />
                      </linearGradient>
                      <linearGradient id="ml-bar-graphite" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#6b7280" />
                        <stop offset="100%" stopColor="#374151" />
                      </linearGradient>
                    </defs>
                    {[0, 3, 6, 9, 12].map((tick) => {
                      const y = 170 - (tick / maxMae) * 140;
                      return (
                        <g key={tick}>
                          <line x1="38" y1={y} x2="404" y2={y} stroke="var(--border)" strokeDasharray="3 3" />
                          <text x="30" y={y + 4} textAnchor="end" fontSize="10" fill="var(--text-secondary)">
                            {tick.toFixed(1)}
                          </text>
                        </g>
                      );
                    })}
                    {chartModels.map((mdl, idx) => {
                      const mae = Number(mdl.maeKg);
                      const barH = (mae / maxMae) * 140;
                      const x = 58 + idx * 88;
                      const y = 170 - barH;
                      const isSel = mdl.modelId === selectedModel.modelId;
                      return (
                        <g
                          key={mdl.modelId}
                          onClick={() => setSelectedModelId(mdl.modelId)}
                          className="cursor-pointer"
                        >
                          <rect
                            x={x}
                            y={y}
                            width="54"
                            height={barH}
                            rx="6"
                            fill={isSel ? 'url(#ml-bar-crimson)' : 'url(#ml-bar-graphite)'}
                            stroke={isSel ? 'rgba(243,139,152,0.65)' : 'rgba(255,255,255,0.08)'}
                            strokeWidth="1"
                          />
                          <text x={x + 27} y={y - 6} textAnchor="middle" fontSize="11" fontWeight="600" fill="var(--text-primary)">
                            {mdl.maeKg}
                          </text>
                          <text x={x + 27} y="190" textAnchor="middle" fontSize="10" fill="var(--text-secondary)">
                            {mdl.name.split('_')[0]}
                          </text>
                        </g>
                      );
                    })}
                  </svg>
                </div>

                <div
                  className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-btn)] border p-3.5"
                  style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}
                >
                  <div>
                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                      {isAr ? 'النموذج المحدد (تجريبي)' : 'Selected Model (Demo)'}
                    </div>
                    <div className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                      {selectedModel.algorithm}
                    </div>
                  </div>
                  <div className="text-end">
                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>MAE (Validation)</div>
                    <div className="text-lg font-bold" style={{ color: 'var(--brand-text)' }}>
                      <BidiValue>{selectedModel.maeKg} kg</BidiValue>
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>

            {/* Right Scientific Evidence Panel */}
            <Card className="xl:col-span-3">
              <CardHeader>
                <div className="flex items-center gap-2">
                  <FlaskConical className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                  <CardTitle>{isAr ? 'الأدلة العلمية' : 'Scientific Evidence'}</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div
                  className="rounded-[var(--radius-btn)] border p-3"
                  style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}
                >
                  <div className="font-semibold" style={{ color: 'var(--brand-text)' }}>
                    {isAr ? 'عرض اصطناعي — غير مؤهل صناعيًا' : 'Synthetic demo — not qualified'}
                  </div>
                  <p className="mt-1 text-[11px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                    {isAr
                      ? 'النتائج مبنية على بيانات اصطناعية للتكامل وتجربة المستخدم فقط.'
                      : 'Metrics derive strictly from synthetic fixtures; zero production promotion claimed.'}
                  </p>
                </div>

                <div className="space-y-2" style={{ color: 'var(--text-secondary)' }}>
                  <div><strong style={{ color: 'var(--text-primary)' }}>RMSE:</strong> <BidiValue>{selectedModel.rmseKg} kg</BidiValue></div>
                  <div><strong style={{ color: 'var(--text-primary)' }}>R²:</strong> <BidiValue>{selectedModel.r2}</BidiValue></div>
                  <div><strong style={{ color: 'var(--text-primary)' }}>Protocol:</strong> Hold-out 20%</div>
                </div>

                <div
                  className="rounded-[var(--radius-btn)] border p-3 space-y-1 text-[11px]"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-secondary)' }}
                >
                  <div className="flex items-center gap-1.5 font-semibold" style={{ color: 'var(--status-warning)' }}>
                    <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{isAr ? 'القيود' : 'Limitations'}</span>
                  </div>
                  <p>• Synthetic demonstration only.</p>
                  <p>• Out-of-envelope rows abstain (SQL NULL).</p>
                  <p>• No automatic industrial actuation.</p>
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="registry">
          <Card>
            <CardHeader>
              <div>
                <CardTitle>{isAr ? 'سجل النماذج (تجريبي)' : 'Model Registry (Demo)'}</CardTitle>
                <CardDescription>{isAr ? 'انقر لاختيار نموذج ومقارنته.' : 'Click a row to inspect its synthetic evidence.'}</CardDescription>
              </div>
              <div className="relative w-64">
                <Search className="pointer-events-none absolute top-1/2 start-3 h-3.5 w-3.5 -translate-y-1/2" style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
                <input
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder={isAr ? 'بحث في النماذج...' : 'Search models...'}
                  aria-label="Search models"
                  className="h-9 w-full rounded-[var(--radius-btn)] border ps-9 pe-3 text-xs"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                />
              </div>
            </CardHeader>
            <CardContent>
              <TableContainer ariaLabel="Model registry table">
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>Model Name</TableHeaderCell>
                      <TableHeaderCell>Version</TableHeaderCell>
                      <TableHeaderCell>Algorithm</TableHeaderCell>
                      <TableHeaderCell>MAE (kg)</TableHeaderCell>
                      <TableHeaderCell>R²</TableHeaderCell>
                      <TableHeaderCell>Status</TableHeaderCell>
                      <TableHeaderCell>Notes</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {filteredModels.map((mdl) => (
                      <TableRow
                        key={mdl.modelId}
                        style={mdl.modelId === selectedModel.modelId ? { backgroundColor: 'var(--brand-tint)' } : undefined}
                      >
                        <TableCell>
                          <button
                            type="button"
                            onClick={() => setSelectedModelId(mdl.modelId)}
                            className="font-semibold cursor-pointer hover:underline"
                          >
                            <BidiValue mono>{mdl.name}</BidiValue>
                          </button>
                        </TableCell>
                        <TableCell><BidiValue mono>{mdl.version}</BidiValue></TableCell>
                        <TableCell>{mdl.algorithm}</TableCell>
                        <TableCell><BidiValue className="font-semibold">{mdl.maeKg}</BidiValue></TableCell>
                        <TableCell><BidiValue>{mdl.r2}</BidiValue></TableCell>
                        <TableCell><StatusBadge tone="info" label={mdl.evidenceStatus} /></TableCell>
                        <TableCell className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                          {isAr ? mdl.notesAr : mdl.notesEn}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="predictions" className="space-y-4">
          <StatePanel kind="abstention" />
          <Card>
            <CardHeader>
              <div>
                <CardTitle>{isAr ? 'مخرجات التنبؤ والامتناع (تجريبي)' : 'Prediction Samples & Abstention Guard'}</CardTitle>
                <CardDescription>
                  {isAr ? 'الامتناع يُخزّن كـ NULL ولا يُعامل كصفر مطلقًا.' : 'Abstained rows persist SQL NULL and are excluded from numeric cost aggregation.'}
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent>
              <TableContainer ariaLabel="Prediction rows table">
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>Observation ID</TableHeaderCell>
                      <TableHeaderCell>Row</TableHeaderCell>
                      <TableHeaderCell>Predicted Value</TableHeaderCell>
                      <TableHeaderCell>Status</TableHeaderCell>
                      <TableHeaderCell>Rejection Reason</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {overview.predictionSamples.map((s) => (
                      <TableRow key={s.observationId}>
                        <TableCell><BidiValue mono>{s.observationId}</BidiValue></TableCell>
                        <TableCell><BidiValue>{s.rowPosition}</BidiValue></TableCell>
                        <TableCell>
                          {s.predictedValue === null ? (
                            <BidiValue mono className="font-bold">null</BidiValue>
                          ) : (
                            <BidiValue>{s.predictedValue} {s.unit}</BidiValue>
                          )}
                        </TableCell>
                        <TableCell>
                          {s.status === 'abstained' ? (
                            <AbstentionBadge label={t('status.abstained')} />
                          ) : s.status === 'flagged_drift' ? (
                            <StatusBadge tone="warning" label={t('status.flagged_drift')} />
                          ) : (
                            <StatusBadge tone="success" label={t('status.issued')} />
                          )}
                        </TableCell>
                        <TableCell className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                          {isAr ? (s.rejectionReasonAr ?? '—') : (s.rejectionReasonEn ?? '—')}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="evidence">
          <StatePanel kind="unavailable" />
        </TabsContent>
      </Tabs>
    </div>
  );
}
