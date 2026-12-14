import { AlertTriangle, BarChart3, DollarSign, FlaskConical, Lock, ShieldCheck } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { DEMO_BA_BREAKDOWN, DEMO_BA_SCENARIOS } from '@/adapters/demo/workspaceFixtures';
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

export default function DemoAnalyticsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();

  const isAr = locale === 'ar';
  const [activeTab, setActiveTab] = useState('economic');
  const [selectedScenario, setSelectedScenario] = useState('baseline');
  const [currency, setCurrency] = useState('EGP');

  const maxCost = 15000;

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 09-business-analytics.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.analytics')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="contract_supported_provisional" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'التحليلات الاقتصادية والتقييم' : 'Business Analytics'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'ترجمة التنبؤات العلمية إلى أثر اقتصادي استرشادي بقيم عشرية دقيقة (دون ادعاء وفورات فعلية مرصودة).'
                : 'Translate scientific predictions into indicative Decimal financial valuation — never conflated with realized savings.'}
            </p>
          </div>
          <StatusBadge tone="warning" label={isAr ? 'تقييم استرشادي فقط' : 'Indicative Valuation Only'} />
        </div>
      </MediaPosterSlot>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList ariaLabel={isAr ? 'أقسام التحليلات الاقتصادية' : 'Business Analytics sections'}>
          <TabsTrigger value="economic">{isAr ? 'التحليل الاقتصادي' : 'Economic Analysis'}</TabsTrigger>
          <TabsTrigger value="breakdown">{isAr ? 'توزيع التكاليف' : 'Cost Breakdown'}</TabsTrigger>
          <TabsTrigger value="scenarios">{isAr ? 'مقارنة السيناريوهات' : 'Scenarios'}</TabsTrigger>
          <TabsTrigger value="evidence">{isAr ? 'الأدلة والمصدر' : 'Evidence'}</TabsTrigger>
        </TabsList>

        <TabsContent value="economic" className="space-y-5">
          {/* 4 Exact-Decimal KPI Cards */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {[
              { label: isAr ? 'تكلفة الهدر التقديرية (الأساس)' : 'Estimated Baseline Waste Cost', val: 'EGP 24,850.00', icon: <DollarSign className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" /> },
              { label: isAr ? 'تكلفة متجنبة افتراضيًا' : 'Hypothetical Avoided Cost', val: 'EGP 6,250.00', icon: <BarChart3 className="h-4 w-4" style={{ color: 'var(--status-success)' }} aria-hidden="true" /> },
              { label: isAr ? 'سعر الوحدة المعتمد' : 'Approved Unit Cost', val: 'EGP 50.00 / kg', icon: <ShieldCheck className="h-4 w-4" style={{ color: 'var(--status-info)' }} aria-hidden="true" /> },
              { label: isAr ? 'مستوى التأهيل' : 'Qualification Standing', val: isAr ? 'عرض اصطناعي' : 'Synthetic Demo', icon: <FlaskConical className="h-4 w-4" style={{ color: 'var(--status-warning)' }} aria-hidden="true" /> },
            ].map((kpi) => (
              <Card key={kpi.label}>
                <CardContent className="pt-4 pb-4 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{kpi.label}</span>
                    {kpi.icon}
                  </div>
                  <div className="text-xl font-bold" style={{ color: 'var(--text-primary)' }}>
                    <BidiValue>{kpi.val}</BidiValue>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            {/* Left Analysis Configuration */}
            <Card className="xl:col-span-3">
              <CardHeader>
                <CardTitle>{isAr ? 'إعداد التقييم' : 'Analysis Configuration'}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3.5 text-xs">
                <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Prediction Reference</div>
                  <div className="mt-1 font-semibold"><BidiValue mono>RF_KnittingWaste (v1.3)</BidiValue></div>
                </div>
                <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Approved Economic Input</div>
                  <div className="mt-1 font-semibold"><BidiValue mono>EcoInputs_Textile_Q1 (v1.2)</BidiValue></div>
                </div>
                <div className="space-y-1.5">
                  <span style={{ color: 'var(--text-secondary)' }}>{isAr ? 'العملة' : 'Currency'}</span>
                  <Select
                    value={currency}
                    onValueChange={setCurrency}
                    ariaLabel="Currency"
                    className="w-full"
                    options={[{ value: 'EGP', label: 'EGP — Egyptian Pound' }]}
                  />
                </div>
                <Button variant="primary" size="md" disabled className="w-full">
                  <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{isAr ? 'تشغيل التحليل (غير متاح)' : 'Run analysis (Unavailable)'}</span>
                </Button>
                <p className="text-[11px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                  {isAr
                    ? 'تنفيذ محرك التحليلات الاقتصادية يُفعّل بعد تجميد واجهة الخادم.'
                    : 'Live BA execution activates only after Backend API freeze.'}
                </p>
              </CardContent>
            </Card>

            {/* Center Horizontal Cost Breakdown Bar Chart + Scenario Comparison */}
            <div className="min-w-0 xl:col-span-6 space-y-5">
              <Card>
                <CardHeader>
                  <div>
                    <CardTitle>{isAr ? 'توزيع التكلفة الاسترشادية للهدر (تجريبي)' : 'Cost Breakdown (Indicative, Demo)'}</CardTitle>
                    <CardDescription>
                      {isAr
                        ? 'إجمالي تكلفة الهدر لخط الأساس: EGP 24,850.00 (497.0 kg × EGP 50.00/kg).'
                        : 'Baseline waste valuation totaling EGP 24,850.00 (497.0 kg × EGP 50.00/kg).'}
                    </CardDescription>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  {DEMO_BA_BREAKDOWN.map((row, idx) => {
                    const widthPct = Math.round((row.costEgp / maxCost) * 100);
                    return (
                      <div key={row.categoryEn} className="space-y-1 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                            {isAr ? row.categoryAr : row.categoryEn}
                          </span>
                          <span style={{ color: 'var(--text-secondary)' }}>
                            <BidiValue className="font-semibold">
                              EGP {row.costEgp.toLocaleString('en-US', { minimumFractionDigits: 2 })}
                            </BidiValue>{' '}
                            (<BidiValue>{row.pct}</BidiValue>)
                          </span>
                        </div>
                        <div className="h-3.5 w-full overflow-hidden rounded-full" style={{ backgroundColor: 'var(--surface-elevated)' }}>
                          <div
                            className="h-full rounded-full transition-all duration-300"
                            style={{
                              width: `${widthPct}%`,
                              background:
                                idx === 0
                                  ? 'linear-gradient(90deg, #9b2238 0%, #e03c53 100%)'
                                  : 'linear-gradient(90deg, #4b5563 0%, #6b7280 100%)',
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <div>
                    <CardTitle>{isAr ? 'مقارنة السيناريوهات الاقتصادية (تجريبي)' : 'Scenario Comparison (Demo)'}</CardTitle>
                    <CardDescription>
                      {isAr ? 'مقارنة متسقة بسعر وحدة معتمد ثابت EGP 50.00/kg.' : 'Baseline vs. hypothetical integrated plan at fixed EGP 50.00/kg.'}
                    </CardDescription>
                  </div>
                </CardHeader>
                <CardContent>
                  <TableContainer ariaLabel="Economic scenario comparison">
                    <Table>
                      <TableHead>
                        <tr>
                          <TableHeaderCell>{isAr ? 'السيناريو' : 'Scenario'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الهدر (kg)' : 'Pred. Waste'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'التكلفة (EGP)' : 'Indicative Cost'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الفرق' : 'Delta'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'سعر الوحدة' : 'Rate'}</TableHeaderCell>
                        </tr>
                      </TableHead>
                      <TableBody>
                        {DEMO_BA_SCENARIOS.map((sc) => (
                          <TableRow
                            key={sc.id}
                            style={selectedScenario === sc.id ? { backgroundColor: 'var(--brand-tint)' } : undefined}
                          >
                            <TableCell>
                              <button
                                type="button"
                                onClick={() => setSelectedScenario(sc.id)}
                                className="font-semibold cursor-pointer hover:underline text-start"
                              >
                                {isAr ? sc.nameAr : sc.nameEn}
                              </button>
                            </TableCell>
                            <TableCell><BidiValue>{sc.wasteKg} kg</BidiValue></TableCell>
                            <TableCell><BidiValue className="font-semibold">EGP {sc.costEgp}</BidiValue></TableCell>
                            <TableCell>
                              <BidiValue className="font-semibold" >
                                {sc.deltaLabel}
                              </BidiValue>
                            </TableCell>
                            <TableCell><BidiValue>{sc.unitRate}</BidiValue></TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </CardContent>
              </Card>
            </div>

            {/* Right Financial Provenance & Non-Realized Savings Guard */}
            <Card className="xl:col-span-3">
              <CardHeader>
                <CardTitle>{isAr ? 'الأدلة المالية والمصدر' : 'Financial Provenance'}</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}>
                  <div className="font-semibold" style={{ color: 'var(--brand-text)' }}>
                    {isAr ? 'عرض استرشادي فقط' : 'Indicative valuation only'}
                  </div>
                  <p className="mt-1 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                    {isAr ? 'أرقام عشرية دقيقة للتحقق من التجربة وليست توقعًا ماليًا ملزمًا.' : 'Exact decimal strings from synthetic fixtures — not a realized financial forecast.'}
                  </p>
                </div>

                <div className="rounded-[var(--radius-btn)] border p-3 space-y-1.5" style={{ backgroundColor: 'var(--status-warning-bg)', borderColor: 'var(--status-warning-border)' }}>
                  <div className="flex items-center gap-1.5 font-semibold" style={{ color: 'var(--status-warning)' }}>
                    <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{isAr ? 'الوفورات الفعلية: غير متاحة' : 'Realized savings: unavailable'}</span>
                  </div>
                  <p className="text-[11px]" style={{ color: 'var(--text-primary)' }}>
                    {isAr
                      ? 'يتطلب رصد الوفورات الفعلية تشغيلًا صناعيًا حيًا وتأهيلًا ميدانيًا معتمدًا.'
                      : 'Measuring realized savings requires qualified live plant execution outside this demo.'}
                  </p>
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="breakdown">
          <Card>
            <CardHeader>
              <CardTitle>{isAr ? 'جدول تفصيل التكلفة الاسترشادية' : 'Detailed Indicative Cost Breakdown'}</CardTitle>
            </CardHeader>
            <CardContent>
              <TableContainer ariaLabel="Cost breakdown table">
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>{isAr ? 'فئة الهدر' : 'Waste Category'}</TableHeaderCell>
                      <TableHeaderCell>{isAr ? 'التكلفة الاسترشادية (EGP)' : 'Indicative Cost (EGP)'}</TableHeaderCell>
                      <TableHeaderCell>{isAr ? 'النسبة' : 'Share'}</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {DEMO_BA_BREAKDOWN.map((b) => (
                      <TableRow key={b.categoryEn}>
                        <TableCell className="font-medium">{isAr ? b.categoryAr : b.categoryEn}</TableCell>
                        <TableCell><BidiValue>EGP {b.costEgp.toLocaleString('en-US', { minimumFractionDigits: 2 })}</BidiValue></TableCell>
                        <TableCell><BidiValue>{b.pct}</BidiValue></TableCell>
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
              <CardTitle>{isAr ? 'مقارنة خط الأساس والبديل المتكامل' : 'Baseline vs. Hypothetical Alternative'}</CardTitle>
            </CardHeader>
            <CardContent className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'ينخفض الهدر المتوقع من 497.0 kg إلى 372.0 kg (-25.2%)، وتنخفض التكلفة الاسترشادية من EGP 24,850.00 إلى EGP 18,600.00 (-EGP 6,250.00) بسعر وحدة معتمد EGP 50.00/kg.'
                : 'Predicted knitting waste moves from 497.0 kg to 372.0 kg (-25.2%), reducing indicative cost from EGP 24,850.00 to EGP 18,600.00 (-EGP 6,250.00) at the approved EGP 50.00/kg rate.'}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="evidence">
          <Card>
            <CardHeader>
              <CardTitle>{isAr ? 'سجل المصدر الاقتصادي' : 'Economic Input Provenance'}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <div>• Operation: <BidiValue mono>GET getFinancialResult</BidiValue> (Provisional Contract)</div>
              <div>• Unit Rate Revision: <BidiValue mono>EcoInputs_Textile_Q1 (v1.2)</BidiValue> — <BidiValue>EGP 50.00 / kg</BidiValue></div>
              <div>• Precision Standard: Exact Decimal string transport (`Money.amount: string`)</div>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
