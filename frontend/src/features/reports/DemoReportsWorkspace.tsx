import { CheckCircle2, FileBarChart2, Lock, Search } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { DEMO_REPORTS, type DemoReportItem } from '@/adapters/demo/workspaceFixtures';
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
import { StatusBadge } from '@/components/ui/StatusBadge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';
import { TaqaMindLogo } from '@/components/ui/TaqaMindLogo';

export default function DemoReportsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();

  const isAr = locale === 'ar';
  const [categoryTab, setCategoryTab] = useState('All');
  const [query, setQuery] = useState('');
  const [selectedId, setSelectedId] = useState<string>(DEMO_REPORTS[0]!.reportId);

  const selected: DemoReportItem =
    DEMO_REPORTS.find((r) => r.reportId === selectedId) ?? DEMO_REPORTS[0]!;

  const filtered = DEMO_REPORTS.filter((r) => {
    const q = query.trim().toLowerCase();
    const matchesCat = categoryTab === 'All' || r.category === categoryTab;
    const matchesQ =
      !q ||
      r.titleEn.toLowerCase().includes(q) ||
      r.titleAr.includes(q) ||
      r.reportId.toLowerCase().includes(q);
    return matchesCat && matchesQ;
  });

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 13-reports-evidence.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.reports')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="preview_only" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'مركز التقارير والأدلة' : 'Reports & Evidence Center'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'معاينة تقارير تنفيذية وعلمية موثقة بسلسلة المصدر؛ عمليات التصدير PDF/Excel/CSV معطّلة بوضوح لحين جاهزية الخادم.'
                : 'Preview branded executive and scientific evidence packs; unsupported export endpoints remain explicitly disabled.'}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {(['PDF', 'Excel', 'CSV'] as const).map((fmt) => (
              <Button key={fmt} variant="secondary" size="sm" disabled title={`${fmt} export availability pending`}>
                <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{fmt} ({isAr ? 'غير متاح' : 'Pending'})</span>
              </Button>
            ))}
          </div>
        </div>
      </MediaPosterSlot>

      <Tabs value={categoryTab} onValueChange={setCategoryTab}>
        <TabsList ariaLabel={isAr ? 'تصنيفات التقارير' : 'Report categories'}>
          <TabsTrigger value="All">{isAr ? 'الكل' : 'All'}</TabsTrigger>
          <TabsTrigger value="Executive">{isAr ? 'تنفيذي' : 'Executive'}</TabsTrigger>
          <TabsTrigger value="Scientific">{isAr ? 'علمي' : 'Scientific'}</TabsTrigger>
          <TabsTrigger value="Economic">{isAr ? 'اقتصادي' : 'Economic'}</TabsTrigger>
          <TabsTrigger value="Optimization">{isAr ? 'تحسين' : 'Optimization'}</TabsTrigger>
          <TabsTrigger value="Decisions">{isAr ? 'قرارات' : 'Decisions'}</TabsTrigger>
          <TabsTrigger value="Evidence">{isAr ? 'أدلة' : 'Evidence'}</TabsTrigger>
        </TabsList>

        <TabsContent value={categoryTab}>
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            {/* Left Report Library + Provenance */}
            <div className="min-w-0 xl:col-span-6 space-y-5">
              <Card>
                <CardHeader>
                  <div>
                    <CardTitle>{isAr ? 'مكتبة التقارير (تجريبي)' : 'Report Library'}</CardTitle>
                    <CardDescription>{isAr ? 'اختر تقريرًا لعرضه في المعاينة المباشرة.' : 'Select a report to inspect its branded layout.'}</CardDescription>
                  </div>
                  <div className="relative w-56">
                    <Search className="pointer-events-none absolute top-1/2 start-3 h-3.5 w-3.5 -translate-y-1/2" style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
                    <input
                      type="search"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      placeholder={isAr ? 'ابحث في التقارير...' : 'Search reports...'}
                      aria-label="Search reports"
                      className="h-9 w-full rounded-[var(--radius-btn)] border ps-9 pe-3 text-xs"
                      style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                    />
                  </div>
                </CardHeader>
                <CardContent>
                  <TableContainer ariaLabel="Report library table">
                    <Table>
                      <TableHead>
                        <tr>
                          <TableHeaderCell>{isAr ? 'عنوان التقرير' : 'Report Title'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'النوع' : 'Type'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الإصدار' : 'Rev'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الحالة' : 'Status'}</TableHeaderCell>
                        </tr>
                      </TableHead>
                      <TableBody>
                        {filtered.map((rep) => (
                          <TableRow
                            key={rep.reportId}
                            style={rep.reportId === selected.reportId ? { backgroundColor: 'var(--brand-tint)' } : undefined}
                          >
                            <TableCell>
                              <button
                                type="button"
                                onClick={() => setSelectedId(rep.reportId)}
                                className="text-start font-semibold cursor-pointer hover:underline"
                              >
                                {isAr ? rep.titleAr : rep.titleEn}
                              </button>
                              <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                <BidiValue mono>{rep.reportId}</BidiValue> · <BidiValue mono>{rep.generatedLabel}</BidiValue>
                              </div>
                            </TableCell>
                            <TableCell>{rep.category}</TableCell>
                            <TableCell><BidiValue mono>{rep.revision}</BidiValue></TableCell>
                            <TableCell>
                              <StatusBadge
                                tone={rep.status === 'Ready' ? 'success' : 'warning'}
                                label={rep.status}
                              />
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <div className="flex items-center gap-2">
                    <FileBarChart2 className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                    <CardTitle>{isAr ? 'مصدر الأدلة وسياقها' : 'Evidence Provenance & Context'}</CardTitle>
                  </div>
                </CardHeader>
                <CardContent className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 text-xs">
                  {[
                    { k: 'Dataset Revision', v: 'Production_Batches_Q4 v1.3', s: 'Confirmed' },
                    { k: 'Model Reference', v: 'RF_KnittingWaste v1.3', s: 'Confirmed' },
                    { k: 'Economic Inputs', v: 'EcoInputs_Textile_Q1 v1.2', s: 'Confirmed' },
                    { k: 'Human Review', v: 'Executive approval gate', s: 'Pending' },
                  ].map((item) => (
                    <div
                      key={item.k}
                      className="flex items-center justify-between gap-2 rounded-[var(--radius-btn)] border p-3"
                      style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                    >
                      <div>
                        <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>{item.k}</div>
                        <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}><BidiValue>{item.v}</BidiValue></div>
                      </div>
                      <StatusBadge tone={item.s === 'Confirmed' ? 'success' : 'warning'} label={item.s} />
                    </div>
                  ))}
                </CardContent>
              </Card>
            </div>

            {/* Right Branded Live Document Preview matching 13-reports-evidence.png */}
            <Card className="xl:col-span-6">
              <CardHeader>
                <div>
                  <CardTitle>{isAr ? 'معاينة التقرير الرسمي' : 'Branded Report Preview'}</CardTitle>
                  <CardDescription><BidiValue mono>{selected.reportId}</BidiValue> · {selected.revision}</CardDescription>
                </div>
                <StatusBadge tone="warning" label={isAr ? 'تقرير توضيحي اصطناعي' : 'Illustrative Synthetic Report'} />
              </CardHeader>
              <CardContent>
                {/* Clean Print-Style Branded Sheet — explicitly scoped to Light ink tokens */}
                <div
                  className="rounded-[var(--radius-card)] border p-5 space-y-4 bg-white text-[#202326]"
                  style={{
                    borderColor: 'var(--border-strong)',
                    ['--text-primary' as string]: '#202326',
                    ['--text-secondary' as string]: '#59616d',
                    ['--brand' as string]: '#b72e43',
                    ['--brand-text' as string]: '#a61c31',
                    ['--brand-action' as string]: '#922c40',
                    ['--brand-border' as string]: 'rgba(183, 46, 67, 0.32)',
                    ['--surface-subtle' as string]: '#f8f9fb',
                  }}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#dadde2] pb-3">
                    <div dir="ltr" className="space-y-1">
                      <TaqaMindLogo showSubtitle />
                      <div className="text-sm font-bold text-[#202326] pt-1">
                        {isAr ? selected.titleAr : selected.titleEn}
                      </div>
                      <div className="text-[11px] text-[#59616d]">
                        {t(`sectors.${activeFactory.sector}`)} | {isAr ? activeFactory.nameAr : activeFactory.nameEn}
                      </div>
                    </div>
                    <div className="rounded-[var(--radius-btn)] border border-[#f5a6b2] bg-[#fef2f4] px-3 py-2 text-[11px] text-[#a61c31]">
                      <div className="font-semibold">Illustrative Report</div>
                      <div>Synthetic demo — not qualified</div>
                      <div className="font-mono mt-0.5">{selected.reportId} ({selected.revision})</div>
                    </div>
                  </div>

                  <p className="text-xs leading-relaxed text-[#59616d]">
                    {isAr ? selected.summaryAr : selected.summaryEn}
                  </p>

                  {/* Consistent Key Results & Visual Cost Comparison */}
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div className="space-y-2">
                      <h3 className="text-xs font-bold text-[#202326]">Key Results (Consistent Fixture)</h3>
                      <table className="w-full text-[11px] border-collapse">
                        <thead>
                          <tr className="border-b border-[#dadde2] text-[#59616d]">
                            <th className="py-1 text-start">Indicator</th>
                            <th className="py-1 text-end">Baseline</th>
                            <th className="py-1 text-end">Integrated</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#eceef1] tabular-nums">
                          <tr><td className="py-1.5">Knitting Waste</td><td className="text-end">497.0 kg</td><td className="text-end font-semibold">372.0 kg</td></tr>
                          <tr><td className="py-1.5">Indicative Cost</td><td className="text-end">EGP 24,850.00</td><td className="text-end font-semibold">EGP 18,600.00</td></tr>
                          <tr><td className="py-1.5">Makespan</td><td className="text-end">48.0 h</td><td className="text-end font-semibold">46.0 h</td></tr>
                          <tr><td className="py-1.5">Utilization</td><td className="text-end">92%</td><td className="text-end font-semibold">95%</td></tr>
                        </tbody>
                      </table>
                    </div>

                    <div className="rounded-[var(--radius-btn)] border border-[#dadde2] bg-[#f8f9fb] p-3 space-y-2">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="font-bold text-[#202326]">Indicative Cost Comparison</span>
                        <span className="rounded bg-[#ecfdf3] px-1.5 py-0.5 font-semibold text-[#166534]">-25.2%</span>
                      </div>
                      <svg viewBox="0 0 220 110" role="img" aria-label="Report indicative cost comparison" className="w-full h-auto">
                        <rect x="34" y="18" width="52" height="72" rx="4" fill="#8b949e" />
                        <text x="60" y="13" textAnchor="middle" fontSize="9.5" fontWeight="600" fill="#202326">24,850</text>
                        <text x="60" y="103" textAnchor="middle" fontSize="9" fill="#59616d">Baseline</text>

                        <rect x="128" y="36" width="52" height="54" rx="4" fill="#922c40" />
                        <text x="154" y="31" textAnchor="middle" fontSize="9.5" fontWeight="600" fill="#a61c31">18,600</text>
                        <text x="154" y="103" textAnchor="middle" fontSize="9" fill="#59616d">Integrated</text>
                      </svg>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 rounded-[var(--radius-btn)] border border-[#86efac] bg-[#ecfdf3] px-3 py-2 text-[11px] text-[#166534]">
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>
                      <strong>Recommendation (Demo):</strong> Submit integrated plan for human review — zero automatic actuation.
                    </span>
                  </div>
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
