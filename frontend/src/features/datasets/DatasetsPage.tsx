import { lazy } from 'react';
import { WorkspaceMode } from '@/app/RouteWrapper';
import { MappingRow, UnitHelp, MappingSummary } from '@/components/MappingRow';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  FileSpreadsheet,
  Play,
  RefreshCw,
  ShieldAlert,
  UploadCloud,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { TaqaMindApiError, createIdempotencyKey, taqamindApi, type LiveDataset } from '@/api/client';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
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
import { MediaPosterSlot } from '@/components/ui/Media';
import { Select } from '@/components/ui/Select';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';
import { academic, science, csvProblem, bakeryUnits, inspectMapping } from '@/api/csv';

const DemoDatasetsWorkspace = lazy(() => import('./DemoDatasetsWorkspace'));

function LiveDatasetsWorkspace() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const navigate = useNavigate();
  const {
    session,
    activeOrgId,
    activeFactoryId,
    activeFactory,
    scientificTasks,
    activeTaskId,
    setActiveTaskId,
    datasets,
    activeDataset,
    setActiveDataset,
    revisions,
    refreshDatasets,
    refreshRevisions,
    activeRevisionId,
    setActiveRevisionId,
    activeMappingApproval,
    setActiveMappingApproval,
    activeReadiness,
    setActiveReadiness,
    upsertTrackedJob,
    refreshSession,
    handleUnauthorized,
    updateJourneyRefs,
  } = useLiveApi();

  const isAr = locale === 'ar';
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadIdempotencyKey, setUploadIdempotencyKey] = useState<string>(() => createIdempotencyKey('ds-upload'));
  const [unitEntries, setUnitEntries] = useState<Record<string, string>>({});
  const [targets, setTargets] = useState<Record<string, string>>({});
  const [confirmed,setConfirmed] = useState(false);
  const [chosenProcess, setChosenProcess] = useState(science ? 'bakery' : '');

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [liveStatusMsg, setLiveStatusMsg] = useState<string | null>(null);
  const [readinessJobState, setReadinessJobState] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState('mapping');

  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const activeTask = scientificTasks.find(t => t.task_id === activeTaskId && t.process === chosenProcess)
    ?? scientificTasks.find(t => t.task_id === activeTaskId);
  const processCode = activeTask?.process ?? '';
  const columns = activeDataset?.source_columns ?? [];
  const options = activeTask?.mapping_targets ?? {};

  const isPrediction = science && activeDataset?.mapping_purpose==='prediction';
  const required = activeDataset?.required_mapping_fields??[];
  const { mapped, duplicates, valid } = inspectMapping(
    columns, targets, options, unitEntries, required, science ? 'training' : 'manual',
  );
  const complete = activeDataset?.synthetic_reference === academic && columns.length > 0 &&
    activeRevisionId === activeDataset.latest_revision_id && activeDataset.task_id === activeTaskId &&
    activeDataset.process_code === processCode && (academic || valid);
  const resetMapping = (ds: LiveDataset | null) => {
    setLiveError(null);
    setConfirmed(false); setTargets(ds?.mapping_suggestions ?? {});
    setUnitEntries(science ? ds?.unit_suggestions ?? {} : Object.fromEntries((ds?.source_columns ?? []).map(c =>
      [c, academic && Object.hasOwn(bakeryUnits,c) ? bakeryUnits[c]! : ''])));
    setActiveDataset(ds);
    setActiveRevisionId(ds?.latest_revision_id ?? '');
    setActiveMappingApproval(null);
    setActiveReadiness(null);
    setLiveStatusMsg(null);
  };
  const handleChooseFile = (file: File) => {
    if (busyAction) return;
    const problem = csvProblem(file);
    resetMapping(null);
    setSelectedFile(problem ? null : file);
    setLiveError(problem);
    setUploadIdempotencyKey(createIdempotencyKey('ds-upload'));
  };

  const handleUpload = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !selectedFile || !processCode) return;
    setBusyAction('upload');
    setLiveError(null);
    setLiveStatusMsg(null);
    try {
      const current = science ? await refreshSession(session) : session;
      if (!current) {
        setLiveError(isAr ? 'تعذر تأكيد الحساب. سجّل الدخول من جديد. لم يتم إرسال الملف.' : 'Session not verified. Sign in again. No file was sent.');
        return;
      }
      const uploaded = await taqamindApi.uploadDataset(
        activeOrgId,
        activeFactoryId,
        {
          taskId: activeTaskId,
          processCode,
          syntheticReference: academic,
          filename: selectedFile.name,
          csvText: selectedFile,
          csrfToken: current.csrf_token,
          idempotencyKey: uploadIdempotencyKey,
        },
        handleUnauthorized,
      );
      if (!mounted.current) return;
      resetMapping(uploaded);
      setSelectedFile(null);
      updateJourneyRefs({
        datasetId: uploaded.dataset_id,
        revisionId: uploaded.latest_revision_id,
      });
      setLiveStatusMsg(
        isAr?'تم الرفع. راجع الحقول والوحدات.':'File uploaded. Review the columns and units.',
      );
      const refreshed = await Promise.allSettled([refreshDatasets(), refreshRevisions(uploaded.dataset_id)]);
      if (refreshed.some(r => r.status === 'rejected' || !r.value)) setLiveError('Upload saved. Refresh the list.');
      setActiveTab('mapping');
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        const hint = ({
          403: isAr ? 'اترفض الطلب. حدّث الصفحة وتأكد إنك داخل بحساب المحلل في نافذة منفصلة.' : 'Request denied. Reload and check the analyst session in a separate profile.',
          413: 'Maximum file size is 8 MiB.',
          409: 'Check the existing dataset or choose different content.',
          422: 'Check the UTF-8 CSV, filename, unique headers, task and server profile.',
          503: 'Scanning or storage is unavailable. No upload was confirmed.',
        } as Record<number,string>)[err.status];
        setLiveError([err.status ? 'HTTP '+err.status : 'Network error', hint ?? err.detail, err.requestId].filter(Boolean).join(' · '));
      } else {
        setLiveError('Dataset upload failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleApproveMapping = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !activeRevisionId) return;
    setBusyAction('mapping');
    setLiveError(null);
    setLiveStatusMsg(null);
    try {
      if (!complete) return;
      const overrides = Object.fromEntries(columns.filter(c => Object.hasOwn(targets,c) && targets[c] && targets[c] !== c).map(c => [c, targets[c]!]));
      const decision = await taqamindApi.approveDatasetMapping(
        activeOrgId,
        activeFactoryId,
        activeRevisionId,
        {
          ...(science && confirmed ? {target_confirmation:'bakery_batch_waste_kg_v1' as const} : {}),
          confirmed_source_columns: columns,
          column_overrides: overrides,
          source_units: Object.fromEntries(Object.entries(unitEntries).filter(([,u]) => u.trim())),
        },
        session.csrf_token,
        handleUnauthorized,
      );
      if (!mounted.current) return;
      setActiveMappingApproval(decision);
      updateJourneyRefs({ mappingApprovalId: decision.approval_id });
      setLiveStatusMsg(
        isPrediction ? (isAr?'تم اعتماد الربط. راجع الملف والنموذج في استوديو التعلم الآلي قبل تشغيل التنبؤ.':'Mapping approved. Check the file and model in ML Studio before prediction.')
          : science&&!confirmed ? (isAr?'تم اعتماد الربط فقط. لتشغيل الجاهزية، راجع تعريف الفاقد وأكّده إذا كان مطابقًا، ثم اعتمد من جديد.':'Mapping saved only. To run readiness, check the waste definition, confirm if accurate and approve again.')
          : (isAr?'تم اعتماد الربط. افحص الجاهزية.':'Mapping approved. Run readiness.'),
      );
      if (academic || (science && confirmed)) setActiveTab('readiness');
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(err.status === 422
          ? (isAr ? 'راجع الحقول والوحدات. استخدم وحدة متوافقة لكل قياس.' : 'Check that each field is distinct and each source unit is compatible.')
          : `Mapping approval failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Mapping approval failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunReadiness = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !activeRevisionId || !activeMappingApproval || isPrediction || (science && !confirmed)) return;
    setBusyAction('readiness');
    setLiveError(null);
    setLiveStatusMsg(null);
    setReadinessJobState('queued');
    try {
      const submitted = await taqamindApi.submitJob(
        activeOrgId,
        activeFactoryId,
        {
          kind: 'dataset_readiness',
          task_id: activeTaskId,
          dataset_revision_id: activeRevisionId,
          mapping_approval_id: activeMappingApproval.approval_id,
        },
        session.csrf_token,
        createIdempotencyKey('readiness'),
        handleUnauthorized,
      );
      upsertTrackedJob(submitted, { kind: 'dataset_readiness', task_id: activeTaskId });
      setReadinessJobState(submitted.state);

      const finalJob = await taqamindApi.pollJobUntilTerminal(
        activeOrgId,
        activeFactoryId,
        submitted.job_id,
        (j) => {
          upsertTrackedJob(j, { kind: 'dataset_readiness', task_id: activeTaskId });
          setReadinessJobState(j.state);
        },
        handleUnauthorized,
      );

      if (finalJob.state === 'succeeded') {
        const readiness = await taqamindApi.getDatasetReadiness(
          activeOrgId,
          activeFactoryId,
          activeRevisionId,
          handleUnauthorized,
        );
        setActiveReadiness(readiness);
        setLiveStatusMsg(
          readiness.engine_status==='blocked'?(isAr?'البيانات تحتاج مراجعة':'Data needs review'):(isAr?'البيانات جاهزة للتدريب':'Data ready for training'),
        );
        setActiveTab('readiness');
      } else {
        setLiveError(`Readiness job ${finalJob.job_id} ended in state: ${finalJob.state}.`);
      }
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Readiness job failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Readiness execution failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleLoadExistingReadiness = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !activeRevisionId) return;
    setBusyAction('load-readiness');
    setLiveError(null);
    setLiveStatusMsg(null);
    try {
      const readiness = await taqamindApi.getDatasetReadiness(
        activeOrgId,
        activeFactoryId,
        activeRevisionId,
        handleUnauthorized,
      );
      setActiveReadiness(readiness);
      setLiveStatusMsg(
        (isAr?'آخر نتيجة محفوظة':'Last saved assessment')+' · '+readiness.engine_status,
      );
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Load readiness failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Failed to retrieve readiness assessment.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleSelectExistingDataset = (ds: LiveDataset) => {
    if (busyAction) return;
    setSelectedFile(null);
    setActiveTaskId(ds.task_id);
    setChosenProcess(ds.process_code ?? '');
    resetMapping(ds);
    setActiveTab('mapping');
    updateJourneyRefs({ datasetId: ds.dataset_id, revisionId: ds.latest_revision_id });
    void refreshRevisions(ds.dataset_id);
  };

  if(science && activeFactory && !activeFactory.can_prepare) return <Card><CardContent className="p-6 space-y-4">
    <h1>{isAr?'مراجعة النماذج':'Model review'}</h1>
    <p>{isAr?'رفع البيانات يحتاج حساب المحلل. راجع النماذج من هنا.':'Uploads require analyst access. Open ML Studio to review models.'}</p>
    <Button onClick={()=>void navigate('/workspace/ml')}>{isAr?'مراجعة النماذج':'Review models'}</Button>
  </CardContent></Card>;
  return (
    <div className="space-y-5 tm-enter" data-testid="live-datasets-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('nav.datasets')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={academic ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Live API · Local Bakery' : 'Live API · Synthetic') : (isAr?'ملف المصنع':'Factory file')} />
              {activeFactory && <StatusBadge tone="neutral" label={activeFactory.name} />}
              <StatusBadge tone="neutral" label={science?(isAr?'مخبوزات':'Bakery'):processCode} />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'تجهيز بيانات التدريب' : 'Data Workspace'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {science ? (isAr ? 'ارفع سجل المخبز بالفاقد الفعلي. اختار وحدة كل عمود زي ما هي مكتوبة في ملفك، وبعدها افحص جاهزية البيانات.' : 'Upload past bakery batches with measured waste. Choose units as recorded in your file, then check readiness.') : academic ? 'Synthetic CSV only' : isAr ? 'ارفع ملف CSV ثم اربط الأعمدة وحدد وحدات القياس. التشغيل العلمي غير متاح.' : 'Upload UTF-8 CSV up to 8 MiB and confirm the mapping. Scientific execution is unavailable.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {scientificTasks.length > 0 && (
              <Select
                value={processCode + '/' + activeTaskId}
                onValueChange={(v) => {
                  if (busyAction) return;
                  const [process, task] = v.split('/');
                  setChosenProcess(process!);
                  setActiveTaskId(task!);
                  resetMapping(null);
                  setSelectedFile(null);
                }}
                ariaLabel="Scientific task"
                options={scientificTasks.filter(t=>!science || (t.process==='bakery' && t.task_id==='pre_production_waste_kg')).map((tk) => ({
                  value: tk.process + '/' + tk.task_id,
                  label: science?(isAr?'توقع فاقد الإنتاج':'Production waste forecast'):tk.task_id,
                }))}
              />
            )}
            <Button
              variant="secondary"
              size="sm"
              disabled={!session}
              onClick={() => void refreshDatasets()}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{isAr ? 'تحديث' : 'Refresh'}</span>
            </Button>
          </div>
        </div>
      </MediaPosterSlot>

      {liveError && (
        <div
          role="alert"
          data-testid="live-datasets-error"
          className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-3 text-xs"
          style={{
            backgroundColor: 'var(--status-error-bg)',
            borderColor: 'var(--status-error-border)',
            color: 'var(--status-error)',
          }}
        >
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{liveError}</span>
        </div>
      )}

      {liveStatusMsg && (
        <div
          role="status"
          data-testid="live-datasets-status"
          className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-3 text-xs"
          style={{
            backgroundColor: 'var(--status-info-bg)',
            borderColor: 'var(--status-info-border)',
            color: 'var(--text-primary)',
          }}
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-info)' }} aria-hidden="true" />
          <span>{liveStatusMsg}</span>
        </div>
      )}

      {/* Upload Dropzone + Live Pipeline Counters */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            const f = e.dataTransfer.files[0];
            if (f) handleChooseFile(f);
          }}
          className="xl:col-span-7 flex flex-wrap items-center justify-between gap-4 rounded-[var(--radius-card)] border-2 border-dashed p-5"
          style={{ backgroundColor: 'var(--surface)', borderColor: 'var(--border-strong)' }}
        >
          <div className="flex items-center gap-3 min-w-0">
            <span
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[var(--radius-btn)] border"
              style={{ backgroundColor: 'var(--brand-tint)', borderColor: 'var(--brand-border)' }}
            >
              <UploadCloud className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <div className="text-sm font-semibold truncate" style={{ color: 'var(--text-primary)' }}>
                {selectedFile ? selectedFile.name : isAr ? 'اختر ملف CSV للتدريب/الجاهزية' : 'Select a UTF-8 CSV file'}
              </div>
              <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                <BidiValue mono>
                  {isAr?'ملف CSV بترميز UTF-8':'UTF-8 CSV · 8 MiB max'}
                </BidiValue>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              data-testid="live-dataset-file-input"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) handleChooseFile(f);
                e.target.value = "";
              }}
              className="sr-only"
              aria-label="Choose CSV dataset file"
            />
            <Button variant="secondary" size="sm" onClick={() => fileInputRef.current?.click()} data-testid="live-choose-csv-btn">
              <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{isAr ? 'اختر CSV' : 'Choose CSV'}</span>
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={!session || !activeOrgId || !activeFactoryId || !selectedFile || !processCode || busyAction !== null}
              onClick={() => void handleUpload()}
              data-testid="live-upload-dataset-btn"
            >
              <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{busyAction === 'upload' ? 'Uploading...' : isAr ? 'رفع للخادم الحي' : 'Upload Dataset'}</span>
            </Button>
          </div>
        </div>

        <div className="xl:col-span-5 grid grid-cols-3 gap-3">
          {[
            { label: isAr ? 'مجموعات المصنع' : 'Factory Datasets', val: String(datasets.length) },
            { label: isAr ? 'حالة الربط' : 'Mapping', val: activeMappingApproval ? 'Approved' : 'Pending' },
            { label: isAr ? 'الجاهزية العلمية' : 'Readiness', val: !(academic || science) ? 'Unavailable' : activeReadiness ? activeReadiness.engine_status : readinessJobState ?? 'Not run' },
          ].map((stat) => (
            <Card key={stat.label}>
              <CardContent className="pt-4 pb-4 flex flex-col justify-between h-full">
                <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{stat.label}</span>
                <div className="mt-2 text-lg font-bold truncate" style={{ color: 'var(--text-primary)' }}>
                  <BidiValue mono>{stat.val}</BidiValue>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      </div>

      {/* Main Content + Right Live Pipeline Stepper */}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
        <div className="min-w-0 xl:col-span-8 space-y-4">
          <Card>
            <CardHeader>
              <div>
                <CardTitle>{isAr ? 'مجموعات البيانات المسجلة في المصنع' : 'Registered Factory Datasets (Live)'}</CardTitle>
                <CardDescription>
                  {activeFactory?.name}
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent>
              {datasets.length === 0 ? (
                <p className="py-4 text-xs" style={{ color: 'var(--text-secondary)' }}>
                  {isAr ? 'لا توجد مجموعات بيانات بعد — ارفع ملف CSV أعلاه.' : 'No datasets registered yet for this factory. Upload a CSV above.'}
                </p>
              ) : (
                <TableContainer ariaLabel="Live datasets table">
                  <Table>
                    <TableHead>
                      <tr>
                        <TableHeaderCell>Dataset ID</TableHeaderCell>
                        <TableHeaderCell>Task / Process</TableHeaderCell>
                        <TableHeaderCell>Latest Revision</TableHeaderCell>
                        <TableHeaderCell>Qualification</TableHeaderCell>
                      </tr>
                    </TableHead>
                    <TableBody>
                      {datasets.map((ds) => {
                        const isSel = ds.dataset_id === activeDataset?.dataset_id || ds.latest_revision_id === activeRevisionId;
                        return (
                          <TableRow key={ds.dataset_id} style={isSel ? { backgroundColor: 'var(--brand-tint)' } : undefined}>
                            <TableCell>
                              <button
                                type="button"
                                onClick={() => handleSelectExistingDataset(ds)}
                                className="font-mono text-xs font-semibold hover:underline cursor-pointer"
                                style={{ color: 'var(--text-primary)' }}
                              >
                                <span className="underline">{isAr?'فتح الربط':'Open mapping'}</span>
                              </button>
                            </TableCell>
                            <TableCell>
                              <BidiValue mono className="text-xs">{ds.task_id}</BidiValue>
                              <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{ds.filename}</div>
                            </TableCell>
                            <TableCell><BidiValue mono className="text-xs">{ds.latest_revision_id.slice(0,8)}</BidiValue></TableCell>
                            <TableCell><StatusBadge tone="info" label={ds.synthetic_reference === false ? 'Customer' : ds.synthetic_reference ? 'Synthetic' : 'Unclassified'} /></TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </TableContainer>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardContent className="pt-5">
              <Tabs value={activeTab} onValueChange={setActiveTab}>
                <TabsList ariaLabel="Live dataset workflow tabs">
                  <TabsTrigger value="mapping">{isAr ? 'اعتماد الربط والوحدات' : 'Mapping & Units Approval'}</TabsTrigger>
                  <TabsTrigger value="readiness">{isAr ? 'نتيجة الجاهزية العلمية' : 'Scientific Readiness'}</TabsTrigger>
                  <TabsTrigger value="preview">{isAr ? 'معاينة CSV' : 'CSV Preview'}</TabsTrigger>
                  <TabsTrigger value="revisions">{isAr ? 'الإصدارات' : 'Revisions'}</TabsTrigger>
                </TabsList>

                <TabsContent value="mapping" className="space-y-4 text-xs">
                  <div className="space-y-1.5">
                    <label htmlFor="live-revision-id" className="font-medium" style={{ color: 'var(--text-primary)' }}>
                      {isAr?'الملف المحدد':'Selected file'}
                    </label>
                    <input
                      id="live-revision-id"
                      data-testid="live-revision-id-input"
                      value={activeDataset?.filename??''}
                      readOnly
                      placeholder={isAr?'اختر ملفًا':'Select a file'}
                      className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                      style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                    />
                  </div>

                  {columns.length>0 && <UnitHelp ar={isAr}/>}
                  {science&&columns.length>0&&<MappingSummary ar={isAr} prediction={isPrediction} columns={columns} mapped={mapped} required={activeDataset?.required_mapping_fields??[]} options={options} chosen={unitEntries}/>}
                  {columns.map((col,i) => (
                    <MappingRow key={col} prediction={isPrediction} ar={isAr} column={col} options={options} field={mapped[i]!}
                      candidate={activeDataset?.review_candidates?.[col]} memory={activeDataset?.mapping_memory?.[col]} previous={activeDataset?.previous_units?.[col]} unitHint={activeDataset?.unit_suggestions?.[col]} suggested={activeDataset?.mapping_suggestions?.[col]===mapped[i]}
                      duplicate={duplicates.has(mapped[i]!)}
                      value={unitEntries[col]??''} disabled={!!busyAction}
                      onField={(field,unit)=>{
                        setConfirmed(false);setTargets({...targets,[col]:field});setUnitEntries({...unitEntries,[col]:unit??''});
                        setLiveError(null);setActiveMappingApproval(null);setActiveReadiness(null);setLiveStatusMsg(null);
                      }}
                      onUnit={unit=>{
                        setConfirmed(false);setUnitEntries({...unitEntries,[col]:unit});
                        setLiveError(null);setActiveMappingApproval(null);setActiveReadiness(null);setLiveStatusMsg(null);
                      }}/>
                  ))}
                  {isPrediction&&<p data-testid="prediction-file">{isAr?'ده ملف تنبؤ. مش محتاج قياس الفاقد أو فحص جاهزية التدريب.':'Prediction file. Measured waste and training readiness are not required.'}</p>}
                  {science && !isPrediction && (mapped.includes('waste_quantity_kg') ?
                    <label className="block text-sm"><input type="checkbox" data-testid="confirm-target" checked={confirmed} disabled={!!busyAction}
                      onChange={e=>{setConfirmed(e.target.checked);setActiveMappingApproval(null);setActiveReadiness(null);setLiveStatusMsg(null)}} /> {isAr ?
                      'أؤكد إن الفاقد لكل دفعة بالكيلو من الخلط للتغليف وفق وزن معاير ومراجعة الجودة، بدون بخار الماء أو العجين المعاد استخدامه أو العلف المسترد أو مواد التغليف.' :
                      'I confirm calibrated, QC-checked waste in kg per batch from mixing through packaging, excluding evaporation, reused dough, recoverable feed and packaging materials.'}</label>
                    : <p>{isAr?'اربط عمود وزن الفاقد المقاس لتفعيل فحص الجاهزية.':'Map measured waste to enable readiness.'}</p>)}
                  {science&&!isPrediction&&complete&&!confirmed&&<p data-testid="mapping-only" className="text-sm">
                    {isAr?'الاعتماد دلوقتي هيحفظ الربط فقط. فحص الجاهزية يحتاج تأكيد تعريف الفاقد لو بينطبق على بياناتك.':'Approval saves the mapping only. Readiness requires confirmation that the waste definition matches your data.'}
                  </p>}
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      variant="primary"
                      size="md"
                      disabled={!complete || !session || !activeRevisionId || busyAction !== null}
                      onClick={() => void handleApproveMapping()}
                      data-testid="live-approve-mapping-btn"
                    >
                      <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                      <span>{busyAction === 'mapping' ? 'Approving...' : (isAr?'اعتماد الأعمدة والوحدات':'Approve mapping and units')}</span>
                    </Button>
                    {activeMappingApproval && (
                      <span className="font-mono text-[11px]" data-testid="live-mapping-approval-id" style={{ color: 'var(--status-success)' }}>
                        {isAr?'تم الاعتماد':'Approved'}
                      </span>
                    )}
                  </div>
                </TabsContent>

                <TabsContent value="readiness" className="space-y-4 text-xs">
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      variant="primary"
                      size="md"
                      disabled={isPrediction || !(academic || science) || !session || !activeRevisionId || !activeMappingApproval || (science && !confirmed) || busyAction !== null}
                      onClick={() => void handleRunReadiness()}
                      data-testid="live-run-readiness-btn"
                    >
                      <Play className="h-4 w-4" aria-hidden="true" />
                      <span>{busyAction === 'readiness' ? `Running (${readinessJobState ?? 'queued'})...` : (isAr?'افحص جاهزية البيانات':'Check readiness')}</span>
                    </Button>
                    <Button
                      variant="secondary"
                      size="md"
                      disabled={!(academic || science) || !session || !activeRevisionId || busyAction !== null}
                      onClick={() => void handleLoadExistingReadiness()}
                      data-testid="live-load-readiness-btn"
                    >
                      <RefreshCw className="h-4 w-4" aria-hidden="true" />
                      <span>{busyAction === 'load-readiness' ? 'Loading...' : (isAr?'عرض آخر فحص':'View last check')}</span>
                    </Button>
                    {readinessJobState && <StatusBadge tone="info" label={`execution job: ${readinessJobState}`} />}
                  </div>

                  {activeReadiness ? (
                    <div
                      data-testid="live-readiness-result"
                      className="rounded-[var(--radius-card)] border p-4 space-y-3"
                      style={{
                        backgroundColor:
                          activeReadiness.engine_status === 'blocked'
                            ? 'var(--status-warning-bg)'
                            : 'var(--surface-subtle)',
                        borderColor:
                          activeReadiness.engine_status === 'blocked'
                            ? 'var(--status-warning-border)'
                            : 'var(--border)',
                      }}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          {activeReadiness.engine_status === 'blocked' ? (
                            <AlertTriangle className="h-4 w-4" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />
                          ) : (
                            <CheckCircle2 className="h-4 w-4" style={{ color: 'var(--status-success)' }} aria-hidden="true" />
                          )}
                          <span className="text-sm font-bold">
                            {isAr?'النتيجة':'Result'} · <BidiValue mono>{activeReadiness.engine_status}</BidiValue>
                          </span>
                        </div>
                        <StatusBadge
                          tone={activeReadiness.engine_status === 'blocked' ? 'warning' : 'success'}
                          label={activeReadiness.engine_status}
                        />
                      </div>

                      {activeReadiness.engine_status === 'blocked' && (
                        <p className="text-xs leading-relaxed" style={{ color: 'var(--status-warning)' }}>
                          {isAr?'راجع بيانات الدفعات والتواريخ والوحدات قبل التدريب.':'Review batch data, timestamps and units before training.'}
                        </p>
                      )}

                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 font-mono text-[11px]">
                        <details><summary>{isAr?'المراجع التقنية':'Technical references'}</summary><div>revision_id: {activeReadiness.revision_id}</div>
                        <div>assessed_revision_id: {activeReadiness.assessed_revision_id}</div>
                        <div>engine_status: {activeReadiness.engine_status}</div>
                        <div>storage_mode: {activeReadiness.mode} (adapter only)</div></details>
                      </div>
                    </div>
                  ) : (
                    <p style={{ color: 'var(--text-secondary)' }}>
                      {(academic || science) ? (isAr?'اعتمد الأعمدة والوحدات أولًا.':'Approve the mapping and units first.') : isAr ? 'التشغيل العلمي غير متاح لبيانات العملاء.' : 'Scientific execution is unavailable for customer data.'}
                    </p>
                  )}
                </TabsContent>

                <TabsContent value="preview">
                  {columns.length ? columns.map(c => <div key={c}><bdi>{c}</bdi></div>) : 'Upload a CSV to inspect verified headers.'}
                </TabsContent>

                <TabsContent value="revisions" className="space-y-2 text-xs">
                  {revisions.length === 0 ? (
                    <p style={{ color: 'var(--text-secondary)' }}>Select a dataset to view its live revisions.</p>
                  ) : (
                    revisions.map((rev) => (
                      <div
                        key={rev.revision_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-btn)] border px-3 py-2"
                        style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                      >
                        <span className="font-mono">
                          {rev.revision_id} · {rev.created_at}
                        </span>
                        <span className="font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                          sha256: {rev.content_sha256.slice(0, 16)}…
                        </span>
                      </div>
                    ))
                  )}
                </TabsContent>
              </Tabs>
            </CardContent>
          </Card>
        </div>

        {/* Right Live Pipeline Checklist */}
        <Card className="xl:col-span-4 h-fit">
          <CardHeader>
            <div>
              <CardTitle>{isAr ? 'خطوات تجهيز الملف' : 'Prepare your data'}</CardTitle>
              <CardDescription>
                {activeRevisionId ? activeDataset?.filename : 'Awaiting CSV upload'}
              </CardDescription>
            </div>
            <StatusBadge tone="info" label={academic ? 'Synthetic Only' : 'Customer CSV'} />
          </CardHeader>
          <CardContent className="space-y-4">
            <ol className="space-y-3 text-xs">
              {[
                {
                  step: isAr?'١. رفع الملف':'1. Upload CSV',
                  desc: activeRevisionId ? activeDataset?.filename : 'Select a CSV file and click Upload Dataset.',
                  done: Boolean(activeRevisionId),
                },
                {
                  step: isAr?'٢. اعتماد الأعمدة والوحدات':'2. Approve mapping and units',
                  desc: activeMappingApproval
                    ? (isAr?'تم الاعتماد':'Approved')
                    : 'Confirm source columns and physical units.',
                  done: Boolean(activeMappingApproval),
                },
                {
                  step: isPrediction ? (isAr?'٣. التنبؤ':'3. Prediction') : (isAr?'٣. التحقق من الجاهزية':'3. Check readiness'),
                  desc: isPrediction ? (isAr?'تابع من استوديو التعلم الآلي.':'Continue in ML Studio.')
                    : science&&!confirmed ? (isAr?'راجع تعريف الفاقد قبل فحص الجاهزية.':'Check the waste definition before readiness.')
                    : !(academic || science) ? 'Unavailable for customer data' : activeReadiness
                    ? activeReadiness.engine_status
                    : (isAr?'شغّل فحص الجاهزية.':'Run the readiness check.'),
                  done: !!activeReadiness && activeReadiness.engine_status!=='blocked',
                },
              ].map((item) => (
                <li
                  key={item.step}
                  className="flex items-start gap-2.5 rounded-[var(--radius-btn)] border p-3"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                >
                  {item.done ? (
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-success)' }} aria-hidden="true" />
                  ) : (
                    <Clock className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />
                  )}
                  <div className="min-w-0">
                    <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>{item.step}</div>
                    <div className="mt-0.5 font-mono text-[10.5px] break-all" style={{ color: 'var(--text-secondary)' }}>
                      {item.desc}
                    </div>
                  </div>
                </li>
              ))}
            </ol>

            <Button
              variant="primary"
              size="md"
              className="w-full"
              disabled={!isPrediction && (!(academic || science) || !activeRevisionId || !activeMappingApproval || (science && (!activeReadiness || activeReadiness.engine_status==='blocked')))}
              onClick={() => void navigate('/workspace/ml')}
              data-testid="live-proceed-to-ml-btn"
            >
              <span>{isAr ? 'الانتقال إلى استوديو التعلم الآلي' : 'Continue to ML Studio'}</span>
              <ArrowRight className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
            </Button>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export function DatasetsPage() {
  return <WorkspaceMode live={LiveDatasetsWorkspace} demo={DemoDatasetsWorkspace} scoped />;
}
