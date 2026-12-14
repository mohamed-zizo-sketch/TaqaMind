import { CheckCircle2, Clock, FlaskConical, GitBranch, Layers, Lock } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { DEMO_OR_ALLOCATIONS, DEMO_OR_MACHINES, DEMO_OR_SCENARIOS, type DemoGanttBlock } from '@/adapters/demo/workspaceFixtures';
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
import { StatusBadge } from '@/components/ui/StatusBadge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';

export default function DemoOptimizationWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();

  const isAr = locale === 'ar';
  const [activeTab, setActiveTab] = useState('scheduling');
  const [scenarioId, setScenarioId] = useState('S1');
  const [objective, setObjective] = useState('makespan');
  const [selectedJob, setSelectedJob] = useState<DemoGanttBlock | null>(null);
  const [constraints, setConstraints] = useState({
    capacity: true,
    precedence: true,
    dueWindows: false,
  });

  const scenario = DEMO_OR_SCENARIOS.find((s) => s.id === scenarioId) ?? DEMO_OR_SCENARIOS[0]!;
  const maxHours = Math.max(16, Math.ceil(Number(scenario.makespanHours)));
  const hourTicks = Array.from({ length: Math.floor(maxHours / 2) + 1 }, (_, i) => i * 2);

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 10-optimization-studio.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.optimization')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="contract_supported_provisional" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'استوديو بحوث العمليات والتحسين' : 'Optimization Studio'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'جدولة الماكينات وتخصيص الموارد مع عرض شفاف لحالة الحل والقيود التشغيلية.'
                : 'Operations Research scheduling and allocation with explicit solver feasibility and illustrative boundaries.'}
            </p>
          </div>
          <StatusBadge tone="success" label={`Solver: ${scenario.solverStatus}`} />
        </div>
      </MediaPosterSlot>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList ariaLabel={isAr ? 'أقسام بحوث العمليات' : 'Operations Research sections'}>
          <TabsTrigger value="scheduling">{isAr ? 'الجدولة (Gantt)' : 'Scheduling'}</TabsTrigger>
          <TabsTrigger value="allocation">{isAr ? 'توزيع الموارد' : 'Allocation'}</TabsTrigger>
          <TabsTrigger value="scenarios">{isAr ? 'السيناريوهات' : 'Scenarios'}</TabsTrigger>
          <TabsTrigger value="evidence">{isAr ? 'أدلة الحل' : 'Evidence'}</TabsTrigger>
        </TabsList>

        <TabsContent value="scheduling" className="space-y-5">
          {/* 4 KPI Summary Cards */}
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            {[
              { label: isAr ? 'المدة الكلية (Makespan)' : 'Makespan', val: `${scenario.makespanHours} h`, badge: isAr ? 'توضيحي' : 'Illustrative', icon: <Clock className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" /> },
              { label: isAr ? 'المهام المجدولة' : 'Scheduled Jobs', val: String(scenario.blocks.length), badge: isAr ? 'توضيحي' : 'Illustrative', icon: <Layers className="h-4 w-4" style={{ color: 'var(--status-info)' }} aria-hidden="true" /> },
              { label: isAr ? 'حالة المحلّل' : 'Solver Status', val: scenario.solverStatus, badge: 'MILP', icon: <CheckCircle2 className="h-4 w-4" style={{ color: 'var(--status-success)' }} aria-hidden="true" /> },
              { label: isAr ? 'وقت الخمول' : 'Total Idle Time', val: `${scenario.idleHours} h`, badge: scenario.id, icon: <GitBranch className="h-4 w-4" style={{ color: 'var(--status-warning)' }} aria-hidden="true" /> },
            ].map((kpi) => (
              <Card key={kpi.label}>
                <CardContent className="pt-4 pb-4 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{kpi.label}</span>
                    {kpi.icon}
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-xl font-bold" style={{ color: 'var(--text-primary)' }}>
                      <BidiValue>{kpi.val}</BidiValue>
                    </span>
                    <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{kpi.badge}</span>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            {/* Left Configuration */}
            <Card className="xl:col-span-3">
              <CardHeader>
                <CardTitle>{isAr ? 'إعداد التحسين' : 'Optimization Configuration'}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4 text-xs">
                <div className="space-y-1.5">
                  <span style={{ color: 'var(--text-secondary)' }}>{isAr ? 'دالة الهدف' : 'Objective Function'}</span>
                  <Select
                    value={objective}
                    onValueChange={setObjective}
                    ariaLabel="Objective function"
                    className="w-full"
                    options={[
                      { value: 'makespan', label: isAr ? 'تقليل المدة الكلية (Makespan)' : 'Minimize makespan' },
                      { value: 'idle', label: isAr ? 'تقليل وقت الخمول' : 'Minimize idle time' },
                    ]}
                  />
                </div>

                <fieldset className="space-y-2">
                  <legend className="text-xs font-medium mb-1.5" style={{ color: 'var(--text-secondary)' }}>
                    {isAr ? 'القيود التشغيلية' : 'Active Constraints'}
                  </legend>
                  {[
                    { key: 'capacity' as const, labelEn: 'Machine capacity (1 job at a time)', labelAr: 'سعة الماكينة (مهمة واحدة في نفس الوقت)' },
                    { key: 'precedence' as const, labelEn: 'Job precedence (technological order)', labelAr: 'أولوية التتابع التكنولوجي للمهام' },
                    { key: 'dueWindows' as const, labelEn: 'Due time windows (where applicable)', labelAr: 'نوافذ مواعيد التسليم' },
                  ].map((c) => (
                    <label key={c.key} className="flex items-start gap-2 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={constraints[c.key]}
                        onChange={(e) =>
                          setConstraints((prev) => ({ ...prev, [c.key]: e.target.checked }))
                        }
                        className="mt-0.5 accent-[#922c40]"
                      />
                      <span style={{ color: 'var(--text-primary)' }}>{isAr ? c.labelAr : c.labelEn}</span>
                    </label>
                  ))}
                </fieldset>

                <div className="space-y-1.5">
                  <span style={{ color: 'var(--text-secondary)' }}>{isAr ? 'السيناريو النشط' : 'Scenario'}</span>
                  <Select
                    value={scenarioId}
                    onValueChange={(next) => {
                      setScenarioId(next);
                      setSelectedJob(null);
                    }}
                    ariaLabel="Optimization scenario"
                    className="w-full"
                    options={DEMO_OR_SCENARIOS.map((s) => ({
                      value: s.id,
                      label: isAr ? s.nameAr : s.nameEn,
                    }))}
                  />
                </div>

                <Button variant="primary" size="md" disabled className="w-full">
                  <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{isAr ? 'تشغيل التحسين (غير متاح)' : 'Run optimization (Unavailable)'}</span>
                </Button>
              </CardContent>
            </Card>

            {/* Center Interactive Gantt Chart matching 10-optimization-studio.png */}
            <div className="min-w-0 xl:col-span-6 space-y-5">
              <Card>
                <CardHeader>
                  <div>
                    <CardTitle>{isAr ? 'جدول الإنتاج (مخطط Gantt)' : 'Production Schedule (Gantt Chart)'}</CardTitle>
                    <CardDescription>
                      {isAr ? 'انقر على أي مهمة لعرض تفاصيل الدفعة والزمن.' : 'Interactive illustrative schedule — click any block to inspect timing.'}
                    </CardDescription>
                  </div>
                  <div className="flex items-center gap-3 text-[11px]">
                    <span className="inline-flex items-center gap-1.5">
                      <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: 'var(--brand-action)' }} aria-hidden="true" />
                      Type A
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                      <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: '#56687a' }} aria-hidden="true" />
                      Type B
                    </span>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div
                    dir="ltr"
                    role="region"
                    aria-label="Production schedule Gantt chart"
                    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
                    tabIndex={0}
                    className="overflow-x-auto rounded-[var(--radius-btn)] border p-3"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                  >
                    <svg viewBox="0 0 600 190" role="img" aria-label="Machine scheduling Gantt visualization" className="w-full min-w-[440px] h-auto">
                      <defs>
                        <linearGradient id="gantt-type-a" x1="0" y1="0" x2="1" y2="0">
                          <stop offset="0%" stopColor="#942038" />
                          <stop offset="100%" stopColor="#d63750" />
                        </linearGradient>
                        <linearGradient id="gantt-type-b" x1="0" y1="0" x2="1" y2="0">
                          <stop offset="0%" stopColor="#3e5166" />
                          <stop offset="100%" stopColor="#60778f" />
                        </linearGradient>
                      </defs>
                      {/* Grid & time axis */}
                      {hourTicks.map((hr) => {
                        const x = 132 + (hr / maxHours) * 448;
                        return (
                          <g key={hr}>
                            <line x1={x} y1="16" x2={x} y2="152" stroke="var(--border)" strokeDasharray="3 3" />
                            <text x={x} y="170" textAnchor="middle" fontSize="10" fill="var(--text-secondary)">
                              {hr}h
                            </text>
                          </g>
                        );
                      })}

                      {/* Machine labels */}
                      {DEMO_OR_MACHINES.map((m, idx) => (
                        <text
                          key={m.id}
                          x="122"
                          y={44 + idx * 44}
                          textAnchor="end"
                          fontSize="11"
                          fontWeight="600"
                          fill="var(--text-primary)"
                        >
                          {m.id} ({m.nameEn.split('(')[1]?.replace(')', '')})
                        </text>
                      ))}

                      {/* Interactive Gantt Bars */}
                      {scenario.blocks.map((blk) => {
                        const x = 132 + (blk.startHour / maxHours) * 448;
                        const w = Math.max(24, (blk.durationHours / maxHours) * 448 - 2);
                        const y = 24 + blk.machineIndex * 44;
                        const isSel = selectedJob?.jobCode === blk.jobCode;
                        return (
                          <g
                            key={blk.jobCode}
                            onClick={() => setSelectedJob(blk)}
                            className="cursor-pointer"
                          >
                            <rect
                              x={x}
                              y={y}
                              width={w}
                              height="30"
                              rx="6"
                              fill={blk.jobType === 'A' ? 'url(#gantt-type-a)' : 'url(#gantt-type-b)'}
                              stroke={isSel ? '#ffffff' : 'rgba(255,255,255,0.22)'}
                              strokeWidth={isSel ? 2 : 1}
                            />
                            <text
                              x={x + w / 2}
                              y={y + 19}
                              textAnchor="middle"
                              fontSize="10.5"
                              fontWeight="600"
                              fill="#ffffff"
                            >
                              {blk.jobCode} ({blk.durationHours.toFixed(1)}h)
                            </text>
                          </g>
                        );
                      })}
                    </svg>
                  </div>

                  {selectedJob && (
                    <div
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-btn)] border px-3 py-2 text-xs"
                      style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}
                    >
                      <span>
                        <strong className="me-2"><BidiValue mono>{selectedJob.jobCode}</BidiValue></strong>
                        Batch <BidiValue mono>{selectedJob.batchRef}</BidiValue> ·{' '}
                        {DEMO_OR_MACHINES[selectedJob.machineIndex]!.nameEn}
                      </span>
                      <BidiValue mono>
                        {selectedJob.startHour.toFixed(1)}h → {(selectedJob.startHour + selectedJob.durationHours).toFixed(1)}h
                      </BidiValue>
                    </div>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>{isAr ? 'مقارنة سيناريوهات الجدولة' : 'Scenario Comparison'}</CardTitle>
                </CardHeader>
                <CardContent>
                  <TableContainer ariaLabel="Optimization scenario comparison">
                    <Table>
                      <TableHead>
                        <tr>
                          <TableHeaderCell>{isAr ? 'السيناريو' : 'Scenario'}</TableHeaderCell>
                          <TableHeaderCell>Makespan</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الخمول' : 'Idle Time'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الفرق' : 'Change'}</TableHeaderCell>
                        </tr>
                      </TableHead>
                      <TableBody>
                        {DEMO_OR_SCENARIOS.map((sc) => (
                          <TableRow
                            key={sc.id}
                            style={sc.id === scenario.id ? { backgroundColor: 'var(--brand-tint)' } : undefined}
                          >
                            <TableCell>
                              <button
                                type="button"
                                onClick={() => setScenarioId(sc.id)}
                                className="font-semibold cursor-pointer hover:underline text-start"
                              >
                                {isAr ? sc.nameAr : sc.nameEn}
                              </button>
                            </TableCell>
                            <TableCell><BidiValue className="font-semibold">{sc.makespanHours} h</BidiValue></TableCell>
                            <TableCell><BidiValue>{sc.idleHours} h</BidiValue></TableCell>
                            <TableCell><BidiValue>{sc.relativeChange}</BidiValue></TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </CardContent>
              </Card>
            </div>

            {/* Right Evidence */}
            <Card className="xl:col-span-3">
              <CardHeader>
                <div className="flex items-center gap-2">
                  <FlaskConical className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                  <CardTitle>{isAr ? 'أدلة التحسين' : 'Optimization Evidence'}</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="space-y-3 text-xs" style={{ color: 'var(--text-secondary)' }}>
                <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}>
                  <div className="font-semibold" style={{ color: 'var(--brand-text)' }}>
                    {isAr ? 'حل توضيحي ممكن' : 'Feasible illustrative schedule'}
                  </div>
                  <p className="mt-1 text-[11px]">Solver: MILP (Demo) · Status: {scenario.solverStatus}</p>
                </div>
                <p>• {isAr ? 'لا يوجد تشغيل آلي للمعدات.' : 'No automatic plant actuation.'}</p>
                <p>• {isAr ? 'تُفعّل عمليات التشغيل الفعلية بعد تجميد الواجهة البرمجية.' : 'Live optimization gated behind Backend API freeze.'}</p>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="allocation">
          <Card>
            <CardHeader>
              <CardTitle>{isAr ? 'توزيع الموارد والسعة (توضيحي)' : 'Resource Allocation Matrix (Illustrative)'}</CardTitle>
            </CardHeader>
            <CardContent>
              <TableContainer ariaLabel="Resource allocation table">
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>{isAr ? 'المورد / الخط' : 'Resource Line'}</TableHeaderCell>
                      <TableHeaderCell>{isAr ? 'المخصص' : 'Allocated'}</TableHeaderCell>
                      <TableHeaderCell>{isAr ? 'السعة' : 'Capacity'}</TableHeaderCell>
                      <TableHeaderCell>{isAr ? 'الاستغلال' : 'Utilization'}</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {DEMO_OR_ALLOCATIONS.map((a) => (
                      <TableRow key={a.resourceEn}>
                        <TableCell className="font-medium">{isAr ? a.resourceAr : a.resourceEn}</TableCell>
                        <TableCell><BidiValue>{a.allocatedTonnes}</BidiValue></TableCell>
                        <TableCell><BidiValue>{a.capacityTonnes}</BidiValue></TableCell>
                        <TableCell><StatusBadge tone="success" label={a.utilization} /></TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="scenarios">
          <Card>
            <CardHeader>
              <CardTitle>{isAr ? 'ملخص مقارنة السيناريوهات' : 'Scenario Trade-off Summary'}</CardTitle>
            </CardHeader>
            <CardContent className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'السيناريو S1 يحقق أقصر مدة إنتاج توضيحية (16.0 h) مع 2.0 h خمول مقارنة بالجدولة التقليدية FIFO (20.0 h).'
                : 'Scenario S1 achieves the shortest illustrative makespan (16.0 h, 2.0 h idle) compared to the FIFO heuristic baseline (20.0 h, 4.5 h idle).'}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="evidence">
          <Card>
            <CardHeader>
              <CardTitle>{isAr ? 'عقد التكامل لبحوث العمليات' : 'OR Provisional Contract Mapping'}</CardTitle>
            </CardHeader>
            <CardContent className="text-xs space-y-1.5" style={{ color: 'var(--text-secondary)' }}>
              <div>• Operation: <BidiValue mono>GET getOptimizationResult</BidiValue> (Provisional Contract)</div>
              <div>• Execution Submission: <BidiValue mono>POST submitJob</BidiValue> — UNAVAILABLE (`worker_artifact_authority_pending`)</div>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
