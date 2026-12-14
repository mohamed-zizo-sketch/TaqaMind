import { Activity, AlertOctagon, ArrowRight, CheckCircle2, Clock, Layers, Lock, Search } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { DEMO_JOBS, type DemoJobItem } from '@/adapters/demo/workspaceFixtures';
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

export default function DemoJobsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();

  const isAr = locale === 'ar';
  const [activeTab, setActiveTab] = useState('jobs');
  const [detailTab, setDetailTab] = useState('execution');
  const [query, setQuery] = useState('');
  const [stateFilter, setStateFilter] = useState('all');
  const [selectedJobId, setSelectedJobId] = useState<string>(DEMO_JOBS[0]!.jobId);

  const selectedJob: DemoJobItem =
    DEMO_JOBS.find((j) => j.jobId === selectedJobId) ?? DEMO_JOBS[0]!;

  const filtered = DEMO_JOBS.filter((j) => {
    const q = query.trim().toLowerCase();
    const matchesQ =
      !q ||
      j.jobId.toLowerCase().includes(q) ||
      j.taskEn.toLowerCase().includes(q) ||
      j.taskAr.includes(q);
    const matchesTab =
      activeTab === 'jobs' ||
      activeTab === 'executions' ||
      (activeTab === 'queue' && (j.state === 'Queued' || j.state === 'Running')) ||
      (activeTab === 'errors' && j.state === 'Failed');
    const matchesState = stateFilter === 'all' || j.state === stateFilter;
    return matchesQ && matchesTab && matchesState;
  });

  const badgeToneForState = (state: DemoJobItem['state']) => {
    switch (state) {
      case 'Completed':
        return 'success' as const;
      case 'Running':
        return 'info' as const;
      case 'Queued':
        return 'warning' as const;
      case 'Failed':
        return 'error' as const;
    }
  };

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 12-jobs-activity.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.jobs')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="unavailable" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'المهام والنشاط العلمي' : 'Jobs & Activity'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'مراقبة لقطة ثابتة للمهام الاصطناعية عبر ML وBA وOR وCEI دون تزييف تقدم حي. إرسال المهام غير متاح حاليًا.'
                : 'Inspect static synthetic job snapshots across ML, BA, OR, and CEI — never fabricating live execution progress.'}
            </p>
          </div>
          <StatusBadge tone="error" label="submitJob: UNAVAILABLE" />
        </div>
      </MediaPosterSlot>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList ariaLabel={isAr ? 'تبويبات المهام' : 'Jobs tabs'}>
          <TabsTrigger value="jobs">{isAr ? 'كل المهام' : 'Jobs'}</TabsTrigger>
          <TabsTrigger value="queue">{isAr ? 'قائمة الانتظار' : 'Queue'}</TabsTrigger>
          <TabsTrigger value="executions">{isAr ? 'التنفيذات' : 'Executions'}</TabsTrigger>
          <TabsTrigger value="errors">{isAr ? 'الأخطاء' : 'Errors'}</TabsTrigger>
        </TabsList>

        <TabsContent value={activeTab} className="space-y-5">
          {/* 4 Snapshot KPI Cards */}
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            {[
              { label: isAr ? 'في الانتظار' : 'Queued', val: '1', icon: <Layers className="h-4 w-4" style={{ color: 'var(--status-warning)' }} aria-hidden="true" /> },
              { label: isAr ? 'قيد التنفيذ (لقطة)' : 'Running (Snapshot)', val: '1', icon: <Activity className="h-4 w-4" style={{ color: 'var(--status-info)' }} aria-hidden="true" /> },
              { label: isAr ? 'مكتمل' : 'Completed', val: '3', icon: <CheckCircle2 className="h-4 w-4" style={{ color: 'var(--status-success)' }} aria-hidden="true" /> },
              { label: isAr ? 'فشل' : 'Failed', val: '1', icon: <AlertOctagon className="h-4 w-4" style={{ color: 'var(--status-error)' }} aria-hidden="true" /> },
            ].map((kpi) => (
              <Card key={kpi.label}>
                <CardContent className="pt-4 pb-4 flex items-center justify-between gap-2">
                  <div>
                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{kpi.label}</div>
                    <div className="mt-1 text-2xl font-bold" style={{ color: 'var(--text-primary)' }}>
                      <BidiValue>{kpi.val}</BidiValue>
                    </div>
                  </div>
                  {kpi.icon}
                </CardContent>
              </Card>
            ))}
          </div>

          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            {/* Left Jobs Inventory */}
            <Card className="xl:col-span-7">
              <CardHeader>
                <div className="flex flex-wrap items-center gap-2.5 w-full">
                  <div className="relative flex-1 min-w-[180px]">
                    <Search className="pointer-events-none absolute top-1/2 start-3 h-3.5 w-3.5 -translate-y-1/2" style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
                    <input
                      type="search"
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      placeholder={isAr ? 'ابحث بمعرف المهمة أو الاسم...' : 'Search by opaque job ID or task...'}
                      aria-label="Search jobs"
                      className="h-9 w-full rounded-[var(--radius-btn)] border ps-9 pe-3 text-xs"
                      style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                    />
                  </div>
                  <Select
                    value={stateFilter}
                    onValueChange={setStateFilter}
                    ariaLabel="Filter job state"
                    options={[
                      { value: 'all', label: isAr ? 'الحالة: الكل' : 'State: All' },
                      { value: 'Running', label: 'Running' },
                      { value: 'Queued', label: 'Queued' },
                      { value: 'Completed', label: 'Completed' },
                      { value: 'Failed', label: 'Failed' },
                    ]}
                  />
                </div>
              </CardHeader>
              <CardContent className="space-y-3">
                <TableContainer ariaLabel="Jobs inventory table">
                  <Table>
                    <TableHead>
                      <tr>
                        <TableHeaderCell>Opaque Job ID</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'المهمة' : 'Task'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'النوع' : 'Type'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'الحالة' : 'State'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'المدة' : 'Duration'}</TableHeaderCell>
                      </tr>
                    </TableHead>
                    <TableBody>
                      {filtered.map((job) => (
                        <TableRow
                          key={job.jobId}
                          style={job.jobId === selectedJob.jobId ? { backgroundColor: 'var(--brand-tint)' } : undefined}
                        >
                          <TableCell className="whitespace-nowrap">
                            <button
                              type="button"
                              onClick={() => setSelectedJobId(job.jobId)}
                              className="font-semibold cursor-pointer hover:underline"
                            >
                              <BidiValue mono>{job.jobId}</BidiValue>
                            </button>
                          </TableCell>
                          <TableCell className="font-medium">
                            {isAr ? job.taskAr : job.taskEn}
                          </TableCell>
                          <TableCell>{job.type}</TableCell>
                          <TableCell>
                            <StatusBadge tone={badgeToneForState(job.state)} label={job.state} />
                          </TableCell>
                          <TableCell><BidiValue mono>{job.durationLabel}</BidiValue></TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
                <p className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  <BidiValue mono>result_id: null</BidiValue> — {isAr ? 'معرّف المهمة المبهم منفصل عن معرّف النتيجة.' : 'Opaque job_id is strictly distinct from nullable result_id pending linkage contract.'}
                </p>
              </CardContent>
            </Card>

            {/* Right Selected Job Details Inspector */}
            <Card className="xl:col-span-5">
              <CardHeader>
                <div>
                  <CardTitle><BidiValue mono>{selectedJob.jobId}</BidiValue></CardTitle>
                  <CardDescription>{isAr ? selectedJob.taskAr : selectedJob.taskEn}</CardDescription>
                </div>
                <StatusBadge tone={badgeToneForState(selectedJob.state)} label={selectedJob.state} />
              </CardHeader>
              <CardContent className="space-y-4">
                <Tabs value={detailTab} onValueChange={setDetailTab}>
                  <TabsList ariaLabel="Job detail tabs">
                    <TabsTrigger value="execution">{isAr ? 'التنفيذ' : 'Timeline'}</TabsTrigger>
                    <TabsTrigger value="inputs">{isAr ? 'المدخلات' : 'Inputs'}</TabsTrigger>
                    <TabsTrigger value="details">{isAr ? 'التفاصيل' : 'Details'}</TabsTrigger>
                  </TabsList>

                  <TabsContent value="execution" className="space-y-3 text-xs">
                    <ol className="space-y-2.5">
                      {[
                        { label: 'Submitted', note: `Job received (${selectedJob.submittedLabel})`, ok: true },
                        { label: 'Claimed', note: 'Scoped scientific worker claim (synthetic snapshot)', ok: selectedJob.state !== 'Queued' },
                        {
                          label: selectedJob.state === 'Failed' ? 'Failed' : selectedJob.state === 'Completed' ? 'Completed' : 'In Progress (Static Snapshot)',
                          note: selectedJob.failureReasonEn ?? 'No live execution timer fabricated in FE demo.',
                          ok: selectedJob.state === 'Completed',
                          err: selectedJob.state === 'Failed',
                        },
                      ].map((step) => (
                        <li
                          key={step.label}
                          className="flex items-start gap-2.5 rounded-[var(--radius-btn)] border p-3"
                          style={{
                            backgroundColor: step.err ? 'var(--status-error-bg)' : 'var(--surface-subtle)',
                            borderColor: step.err ? 'var(--status-error-border)' : 'var(--border)',
                          }}
                        >
                          {step.err ? (
                            <AlertOctagon className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-error)' }} aria-hidden="true" />
                          ) : step.ok ? (
                            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-success)' }} aria-hidden="true" />
                          ) : (
                            <Clock className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-info)' }} aria-hidden="true" />
                          )}
                          <div>
                            <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>{step.label}</div>
                            <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>{step.note}</div>
                          </div>
                        </li>
                      ))}
                    </ol>
                  </TabsContent>

                  <TabsContent value="inputs" className="space-y-2 text-xs">
                    <div className="rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                      <div><strong>Dataset / Input:</strong> <BidiValue mono>{selectedJob.datasetRef}</BidiValue></div>
                      <div className="mt-1"><strong>Engine:</strong> <BidiValue mono>{selectedJob.engine}</BidiValue></div>
                    </div>
                  </TabsContent>

                  <TabsContent value="details" className="space-y-2 text-xs">
                    <div className="rounded-[var(--radius-btn)] border p-3 space-y-1" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                      <div><strong>Opaque Job ID:</strong> <BidiValue mono>{selectedJob.jobId}</BidiValue></div>
                      <div><strong>Result ID:</strong> <BidiValue mono>null (linkage pending)</BidiValue></div>
                      <div><strong>Contract Ops:</strong> <BidiValue mono>getJob, cancelJob (provisional), submitJob (UNAVAILABLE)</BidiValue></div>
                    </div>
                  </TabsContent>
                </Tabs>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <Link
                    to={selectedJob.targetRoute}
                    className="inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-btn)] border px-3.5 text-xs font-semibold hover:bg-[var(--surface-elevated)]"
                    style={{ borderColor: 'var(--border-strong)', color: 'var(--text-primary)' }}
                  >
                    <span>{isAr ? 'الانتقال لمساحة المحرك' : 'Open engine workspace'}</span>
                    <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                  </Link>

                  <Button variant="primary" size="sm" disabled title="cancelJob requires live Backend integration">
                    <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{isAr ? 'إلغاء المهمة (غير متاح)' : 'Cancel Job (Pending)'}</span>
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
