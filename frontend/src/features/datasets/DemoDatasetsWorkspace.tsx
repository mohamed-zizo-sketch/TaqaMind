import {
  ArrowUpDown,
  CheckCircle2,
  Clock,
  FileSpreadsheet,
  Layers,
  Lock,
  Search,
  UploadCloud,
} from 'lucide-react';
import { useRef, useState, type ChangeEvent, type DragEvent } from 'react';
import { useTranslation } from 'react-i18next';
import {
  DEMO_COLUMN_MAPPINGS,
  DEMO_DATASET_PREVIEW_ROWS,
  DEMO_DATASETS,
  type DemoDatasetRecord,
} from '@/adapters/demo/workspaceFixtures';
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
import { StatePanel, type SemanticStateKind } from '@/components/ui/StatePanel';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';

export default function DemoDatasetsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { activeFactory } = useDemoContext();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const isAr = locale === 'ar';
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [sortBy, setSortBy] = useState<'name' | 'rows'>('rows');
  const [sortAsc, setSortAsc] = useState(false);
  const [selectedId, setSelectedId] = useState<string>(DEMO_DATASETS[0]!.datasetId);
  const [activeTab, setActiveTab] = useState('preview');
  const [isDragging, setIsDragging] = useState(false);
  const [localFilePreview, setLocalFilePreview] = useState<{
    name: string;
    headers: string[];
    rows: string[][];
  } | null>(null);
  const [statePreview, setStatePreview] = useState<'normal' | SemanticStateKind>('normal');

  const selectedDataset: DemoDatasetRecord =
    DEMO_DATASETS.find((d) => d.datasetId === selectedId) ?? DEMO_DATASETS[0]!;

  const filtered = [...DEMO_DATASETS]
    .filter((d) => {
      const q = query.trim().toLowerCase();
      const matchesQ = !q || d.name.toLowerCase().includes(q) || d.type.toLowerCase().includes(q);
      const matchesStatus = statusFilter === 'all' || d.readinessStatus === statusFilter;
      return matchesQ && matchesStatus;
    })
    .sort((a, b) => {
      const cmp = sortBy === 'rows' ? a.rows - b.rows : a.name.localeCompare(b.name);
      return sortAsc ? cmp : -cmp;
    });

  const parseCsvFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = typeof reader.result === 'string' ? reader.result : '';
      const lines = text
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean)
        .slice(0, 6);
      if (lines.length === 0) return;
      const headers = lines[0]!.split(',').map((h) => h.trim());
      const rows = lines.slice(1).map((line) => line.split(',').map((c) => c.trim()));
      setLocalFilePreview({ name: file.name, headers, rows });
      setActiveTab('preview');
    };
    reader.readAsText(file);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files[0];
    if (file) parseCsvFile(file);
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) parseCsvFile(file);
  };

  const toggleSort = (col: 'name' | 'rows') => {
    if (sortBy === col) {
      setSortAsc((prev) => !prev);
    } else {
      setSortBy(col);
      setSortAsc(false);
    }
  };

  return (
    <div className="space-y-5 tm-enter">
      {/* Header matching 07-data-workspace.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.datasets')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <ContractCapabilityBadge classification="unavailable" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'مساحة البيانات والجاهزية' : 'Data Workspace'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'إدارة وتجهيز وتأهيل البيانات الصناعية للتحليل العلمي. رفع الملف وحده لا يحقق الجاهزية.'
                : 'Manage, map, and qualify industrial datasets for scientific analysis. Upload alone never establishes readiness.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <StatusBadge tone="info" label="uploadDataset: UNAVAILABLE (default)" />
          </div>
        </div>
      </MediaPosterSlot>

      {/* Drag & Drop CSV Preview Zone + 3 Summary Counters */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={() => setIsDragging(false)}
          onDrop={handleDrop}
          className="xl:col-span-6 flex flex-wrap items-center justify-between gap-4 rounded-[var(--radius-card)] border-2 border-dashed p-5 transition-colors"
          style={{
            backgroundColor: isDragging ? 'var(--brand-tint)' : 'var(--surface)',
            borderColor: isDragging ? 'var(--brand)' : 'var(--border-strong)',
          }}
        >
          <div className="flex items-center gap-3">
            <span
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[var(--radius-btn)] border"
              style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}
            >
              <UploadCloud className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
            </span>
            <div>
              <div className="text-sm font-semibold" style={{ color: 'var(--text-primary)' }}>
                {isAr ? 'اسحب ملف CSV للمعاينة المحلية أو اختر ملفًا' : 'Drag & drop CSV for local preview'}
              </div>
              <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                {isAr
                  ? 'معاينة في المتصفح فقط — الرفع للخادم غير متاح (approved_artifact_custody_pending)'
                  : 'Browser-local preview only — server uploadDataset UNAVAILABLE (approved_artifact_custody_pending)'}
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              onChange={handleFileChange}
              className="sr-only"
              aria-label={isAr ? 'اختر ملف CSV للمعاينة المحلية' : 'Choose local CSV file for preview'}
            />
            <Button variant="secondary" size="sm" onClick={() => fileInputRef.current?.click()}>
              <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{isAr ? 'معاينة CSV محلي' : 'Preview Local CSV'}</span>
            </Button>
            <Button variant="primary" size="sm" disabled title="approved_artifact_custody_pending">
              <Lock className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{isAr ? 'رفع (غير متاح)' : 'Upload (Unavailable)'}</span>
            </Button>
          </div>
        </div>

        <div className="xl:col-span-6 grid grid-cols-3 gap-3">
          {[
            { label: isAr ? 'الإجمالي' : 'Total Datasets', val: '12', icon: <Layers className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" /> },
            { label: isAr ? 'جاهز' : 'Ready', val: '9', icon: <CheckCircle2 className="h-4 w-4" style={{ color: 'var(--status-success)' }} aria-hidden="true" /> },
            { label: isAr ? 'بانتظار الجاهزية' : 'Pending', val: '3', icon: <Clock className="h-4 w-4" style={{ color: 'var(--status-warning)' }} aria-hidden="true" /> },
          ].map((stat) => (
            <Card key={stat.label}>
              <CardContent className="pt-4 pb-4 flex flex-col justify-between h-full">
                <div className="flex items-center justify-between">
                  <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{stat.label}</span>
                  {stat.icon}
                </div>
                <div className="mt-2 text-2xl font-bold" style={{ color: 'var(--text-primary)' }}>
                  <BidiValue>{stat.val}</BidiValue>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      </div>

      {/* Main Inventory Table + Right Readiness Stepper */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="min-w-0 xl:col-span-8 space-y-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center gap-2.5 w-full">
                <div className="relative flex-1 min-w-[180px]">
                  <Search
                    className="pointer-events-none absolute top-1/2 start-3 h-3.5 w-3.5 -translate-y-1/2"
                    style={{ color: 'var(--text-secondary)' }}
                    aria-hidden="true"
                  />
                  <input
                    type="search"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder={isAr ? 'ابحث باسم مجموعة البيانات...' : 'Search datasets by name...'}
                    aria-label={isAr ? 'بحث في مجموعات البيانات' : 'Search datasets'}
                    className="h-9 w-full rounded-[var(--radius-btn)] border ps-9 pe-3 text-xs"
                    style={{
                      backgroundColor: 'var(--surface-subtle)',
                      borderColor: 'var(--border)',
                      color: 'var(--text-primary)',
                    }}
                  />
                </div>
                <Select
                  value={statusFilter}
                  onValueChange={setStatusFilter}
                  ariaLabel={isAr ? 'تصفية الجاهزية' : 'Filter readiness'}
                  options={[
                    { value: 'all', label: isAr ? 'الجاهزية: الكل' : 'Readiness: All' },
                    { value: 'Ready', label: isAr ? 'جاهز' : 'Ready' },
                    { value: 'Pending', label: isAr ? 'معلق' : 'Pending' },
                  ]}
                />
                <Select
                  value={statePreview}
                  onValueChange={(v) => setStatePreview(v as 'normal' | SemanticStateKind)}
                  ariaLabel={isAr ? 'معاينة حالات البيانات' : 'Preview dataset view state'}
                  options={[
                    { value: 'normal', label: isAr ? 'العرض: طبيعي' : 'View: Normal' },
                    { value: 'loading', label: isAr ? 'حالة: تحميل' : 'State: Loading' },
                    { value: 'empty', label: isAr ? 'حالة: فارغ' : 'State: Empty' },
                    { value: 'error', label: isAr ? 'حالة: خطأ' : 'State: Error' },
                  ]}
                />
              </div>
            </CardHeader>

            <CardContent>
              {statePreview !== 'normal' ? (
                <StatePanel
                  kind={statePreview}
                  actionLabel={isAr ? 'العودة للبيانات' : 'Restore dataset view'}
                  onAction={() => setStatePreview('normal')}
                />
              ) : (
                <TableContainer ariaLabel={isAr ? 'جدول مجموعات البيانات' : 'Dataset inventory table'}>
                  <Table>
                    <TableHead>
                      <tr>
                        <TableHeaderCell>
                          <button
                            type="button"
                            onClick={() => toggleSort('name')}
                            className="inline-flex items-center gap-1 uppercase cursor-pointer"
                          >
                            <span>{isAr ? 'مجموعة البيانات' : 'Dataset Name'}</span>
                            <ArrowUpDown className="h-3 w-3" aria-hidden="true" />
                          </button>
                        </TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'الإصدار' : 'Revision'}</TableHeaderCell>
                        <TableHeaderCell>
                          <button
                            type="button"
                            onClick={() => toggleSort('rows')}
                            className="inline-flex items-center gap-1 uppercase cursor-pointer"
                          >
                            <span>{isAr ? 'الصفوف' : 'Rows'}</span>
                            <ArrowUpDown className="h-3 w-3" aria-hidden="true" />
                          </button>
                        </TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'الربط' : 'Mapping'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'الجاهزية' : 'Readiness'}</TableHeaderCell>
                        <TableHeaderCell>{isAr ? 'التحديث' : 'Updated'}</TableHeaderCell>
                      </tr>
                    </TableHead>
                    <TableBody>
                      {filtered.map((ds) => {
                        const active = ds.datasetId === selectedDataset.datasetId;
                        return (
                          <TableRow
                            key={ds.datasetId}
                            style={active ? { backgroundColor: 'var(--brand-tint)' } : undefined}
                          >
                            <TableCell>
                              <button
                                type="button"
                                onClick={() => setSelectedId(ds.datasetId)}
                                className="text-start font-semibold cursor-pointer hover:underline"
                                style={{ color: 'var(--text-primary)' }}
                              >
                                <BidiValue mono>{ds.name}</BidiValue>
                              </button>
                              <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                                {isAr ? ds.factoryNameAr : ds.factoryNameEn}
                              </div>
                            </TableCell>
                            <TableCell><BidiValue mono>{ds.revision}</BidiValue></TableCell>
                            <TableCell><BidiValue>{ds.rows.toLocaleString('en-US')}</BidiValue></TableCell>
                            <TableCell>
                              <StatusBadge
                                tone={ds.mappingStatus === 'Mapped' ? 'success' : 'warning'}
                                label={ds.mappingStatus}
                              />
                            </TableCell>
                            <TableCell>
                              <StatusBadge
                                tone={ds.readinessStatus === 'Ready' ? 'success' : 'warning'}
                                label={ds.readinessStatus}
                              />
                            </TableCell>
                            <TableCell className="whitespace-nowrap">
                              <BidiValue mono className="text-[11px]">{ds.updatedLabel}</BidiValue>
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </TableContainer>
              )}
            </CardContent>
          </Card>

          {/* Bottom Interactive Data Inspection Tabs */}
          <Card>
            <CardContent className="pt-5">
              <Tabs value={activeTab} onValueChange={setActiveTab}>
                <TabsList ariaLabel={isAr ? 'تبويبات فحص البيانات' : 'Dataset inspection tabs'}>
                  <TabsTrigger value="preview">{isAr ? 'معاينة البيانات' : 'Data Preview'}</TabsTrigger>
                  <TabsTrigger value="mapping">{isAr ? 'ربط الأعمدة' : 'Column Mapping'}</TabsTrigger>
                  <TabsTrigger value="units">{isAr ? 'ربط الوحدات' : 'Unit Mapping'}</TabsTrigger>
                  <TabsTrigger value="readiness">{isAr ? 'الجاهزية' : 'Readiness'}</TabsTrigger>
                  <TabsTrigger value="history">{isAr ? 'سجل الإصدارات' : 'Revision History'}</TabsTrigger>
                </TabsList>

                <TabsContent value="preview" className="space-y-3">
                  {localFilePreview && (
                    <div
                      className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-btn)] border px-3 py-2 text-xs"
                      style={{
                        backgroundColor: 'var(--status-info-bg)',
                        borderColor: 'var(--status-info-border)',
                        color: 'var(--status-info)',
                      }}
                    >
                      <span>
                        Local CSV Preview: <BidiValue mono>{localFilePreview.name}</BidiValue> (not uploaded to server)
                      </span>
                      <Button variant="ghost" size="sm" onClick={() => setLocalFilePreview(null)}>
                        {isAr ? 'إغلاق المعاينة' : 'Clear local CSV'}
                      </Button>
                    </div>
                  )}
                  <TableContainer ariaLabel="Dataset row preview">
                    <Table>
                      <TableHead>
                        <tr>
                          {(localFilePreview
                            ? localFilePreview.headers
                            : Object.keys(DEMO_DATASET_PREVIEW_ROWS[0]!)
                          ).map((col) => (
                            <TableHeaderCell key={col}>
                              <BidiValue mono>{col}</BidiValue>
                            </TableHeaderCell>
                          ))}
                        </tr>
                      </TableHead>
                      <TableBody>
                        {localFilePreview
                          ? localFilePreview.rows.map((row, idx) => (
                              <TableRow key={idx}>
                                {row.map((cell, cIdx) => (
                                  <TableCell key={cIdx}><BidiValue mono>{cell}</BidiValue></TableCell>
                                ))}
                              </TableRow>
                            ))
                          : DEMO_DATASET_PREVIEW_ROWS.map((row) => (
                              <TableRow key={row.batch_id}>
                                <TableCell><BidiValue mono>{row.batch_id}</BidiValue></TableCell>
                                <TableCell><BidiValue mono>{row.production_date}</BidiValue></TableCell>
                                <TableCell>{row.product_type}</TableCell>
                                <TableCell><BidiValue>{row.fabric_weight_gsm}</BidiValue></TableCell>
                                <TableCell>{row.dye_color}</TableCell>
                                <TableCell><BidiValue>{row.dye_conc_pct}</BidiValue></TableCell>
                                <TableCell><BidiValue>{row.temperature_c}</BidiValue></TableCell>
                                <TableCell><BidiValue>{row.duration_min}</BidiValue></TableCell>
                              </TableRow>
                            ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </TabsContent>

                <TabsContent value="mapping">
                  <TableContainer ariaLabel="Column mapping table">
                    <Table>
                      <TableHead>
                        <tr>
                          <TableHeaderCell>{isAr ? 'العمود المصدر' : 'Source Column'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الحقل القياسي' : 'Canonical Field'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'النوع' : 'Type'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الحالة' : 'Status'}</TableHeaderCell>
                        </tr>
                      </TableHead>
                      <TableBody>
                        {DEMO_COLUMN_MAPPINGS.map((m) => (
                          <TableRow key={m.sourceColumn}>
                            <TableCell><BidiValue mono>{m.sourceColumn}</BidiValue></TableCell>
                            <TableCell><BidiValue mono>{m.canonicalField}</BidiValue></TableCell>
                            <TableCell>{m.dataType}</TableCell>
                            <TableCell><StatusBadge tone="success" label={m.status} /></TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </TabsContent>

                <TabsContent value="units">
                  <TableContainer ariaLabel="Unit mapping table">
                    <Table>
                      <TableHead>
                        <tr>
                          <TableHeaderCell>{isAr ? 'الحقل القياسي' : 'Canonical Field'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'الوحدة المعتمدة' : 'Approved Unit'}</TableHeaderCell>
                          <TableHeaderCell>{isAr ? 'التحقق' : 'Normalization'}</TableHeaderCell>
                        </tr>
                      </TableHead>
                      <TableBody>
                        {DEMO_COLUMN_MAPPINGS.filter((m) => m.unit !== '—').map((m) => (
                          <TableRow key={m.canonicalField}>
                            <TableCell><BidiValue mono>{m.canonicalField}</BidiValue></TableCell>
                            <TableCell><BidiValue mono>{m.unit}</BidiValue></TableCell>
                            <TableCell><StatusBadge tone="success" label="SI / Canonical" /></TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </TabsContent>

                <TabsContent value="readiness" className="space-y-3 text-xs">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {[
                      { label: 'Schema & Canonical Mapping', ok: selectedDataset.mappingStatus === 'Mapped' },
                      { label: 'Physical Unit Normalization', ok: selectedDataset.readinessStatus === 'Ready' },
                      { label: 'Missingness & Envelope Bounds', ok: selectedDataset.readinessStatus === 'Ready' },
                      { label: 'Tenant & Factory Scope Match', ok: true },
                    ].map((chk) => (
                      <div
                        key={chk.label}
                        className="flex items-center justify-between rounded-[var(--radius-btn)] border p-3"
                        style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                      >
                        <span>{chk.label}</span>
                        <StatusBadge
                          tone={chk.ok ? 'success' : 'warning'}
                          label={chk.ok ? 'Passed' : 'Pending'}
                        />
                      </div>
                    ))}
                  </div>
                </TabsContent>

                <TabsContent value="history" className="space-y-2 text-xs">
                  {[
                    { rev: selectedDataset.revision, date: selectedDataset.updatedLabel, note: 'Schema mapping verified (synthetic demo)' },
                    { rev: 'v1.0', date: '2026-01-20 08:15', note: 'Initial baseline revision registered (synthetic demo)' },
                  ].map((h) => (
                    <div
                      key={h.rev}
                      className="flex items-center justify-between rounded-[var(--radius-btn)] border px-3 py-2.5"
                      style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                    >
                      <span>
                        <BidiValue mono className="font-semibold me-2">{h.rev}</BidiValue>
                        {h.note}
                      </span>
                      <BidiValue mono className="text-[11px] opacity-75">{h.date}</BidiValue>
                    </div>
                  ))}
                </TabsContent>
              </Tabs>
            </CardContent>
          </Card>
        </div>

        {/* Right Selected Dataset Readiness Stepper */}
        <Card className="xl:col-span-4 h-fit">
          <CardHeader>
            <div className="space-y-1">
              <CardTitle><BidiValue mono>{selectedDataset.name}</BidiValue></CardTitle>
              <CardDescription>
                <BidiValue mono>{selectedDataset.revision}</BidiValue> ·{' '}
                <BidiValue>{selectedDataset.rows.toLocaleString('en-US')}</BidiValue>{' '}
                {isAr ? 'صفًا' : 'rows'} · CSV
              </CardDescription>
            </div>
            <StatusBadge tone="brand" label={t('common.demoData')} />
          </CardHeader>
          <CardContent className="space-y-4">
            <ol className="space-y-3 text-xs">
              {[
                {
                  step: isAr ? '1. رفع مجموعة البيانات' : '1. Upload dataset',
                  desc: isAr ? 'ملف CSV مُتحقق منه (معاينة).' : 'CSV artifact validated in synthetic registry.',
                  done: true,
                },
                {
                  step: isAr ? '2. ربط الأعمدة' : '2. Column mapping',
                  desc: `${selectedDataset.mappedColumns}/${selectedDataset.totalColumns} ${isAr ? 'عمودًا مرتبطًا' : 'columns mapped to canonical fields.'}`,
                  done: selectedDataset.mappingStatus === 'Mapped',
                },
                {
                  step: isAr ? '3. ربط الوحدات الفيزيائية' : '3. Unit mapping',
                  desc: isAr ? 'تعريف الوحدات للقياسات الستة.' : 'Units normalized for 6 measured physical fields.',
                  done: selectedDataset.readinessStatus === 'Ready',
                },
                {
                  step: isAr ? '4. مراجعة الجاهزية العلمية' : '4. Readiness review',
                  desc: isAr ? 'التحقق من جودة البيانات والامتناع.' : 'Validate scientific quality & envelope readiness.',
                  done: selectedDataset.readinessStatus === 'Ready',
                },
              ].map((s) => (
                <li
                  key={s.step}
                  className="flex items-start gap-2.5 rounded-[var(--radius-btn)] border p-3"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                >
                  {s.done ? (
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-success)' }} aria-hidden="true" />
                  ) : (
                    <Clock className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />
                  )}
                  <div>
                    <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>{s.step}</div>
                    <div className="mt-0.5 text-[11px]" style={{ color: 'var(--text-secondary)' }}>{s.desc}</div>
                  </div>
                </li>
              ))}
            </ol>

            <Button
              variant="primary"
              size="md"
              className="w-full"
              onClick={() => setActiveTab('mapping')}
            >
              {isAr ? 'مراجعة ربط الأعمدة' : 'Inspect column mapping'}
            </Button>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
