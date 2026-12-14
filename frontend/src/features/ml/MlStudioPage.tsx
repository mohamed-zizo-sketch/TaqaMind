import { FactoryMonitor } from './FactoryMonitor';
import type { BakeryReport } from '@/api/bakery';
import { useBakerySession } from './useBakerySession';
import { DecisionPanel } from './DecisionPanel';
import { Performance } from './Performance';
import { Evaluation, Results } from './BakeryEvidence';
import { acceptsUnit, missingFields } from '@/api/csv';
import type {LiveDataset} from '@/api/client';
import { MappingRow, UnitHelp, MappingSummary } from '@/components/MappingRow';
import { academic, science, csvProblem } from '@/api/csv';
import {
  AlertTriangle,
  ArrowRight,
  BrainCircuit,
  CheckCircle2,
  FileSpreadsheet,
  FlaskConical,
  Lock,
  Play,
  Search,
  ShieldAlert,
  ShieldCheck,
  UploadCloud,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';
import { demoAdapter } from '@/adapters/demo/demoAdapter';
import { DEMO_ML_MODELS } from '@/adapters/demo/workspaceFixtures';
import {
  TaqaMindApiError,
  createIdempotencyKey,
  createUuid,
  findResultByKind,
  taqamindApi,
} from '@/api/client';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { BidiValue } from '@/components/ui/BidiValue';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { ContractCapabilityBadge } from '@/components/ui/ContractCapabilityBadge';
import { MediaPosterSlot } from '@/components/ui/MediaPosterSlot';
import { Select } from '@/components/ui/Select';
import { StatePanel } from '@/components/ui/StatePanel';
import { AbstentionBadge, StatusBadge } from '@/components/ui/StatusBadge';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
  TableRow,
} from '@/components/ui/Table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs';

const PREDICTION_UNIT_DEFAULTS: Record<string, string> = {
  planned_batch_quantity_kg: 'kg',
  planned_raw_material_kg: 'kg',
  planned_processing_temp_c: 'degC',
  planned_processing_duration_min: 'min',
  waste_quantity_kg: 'kg',
};

function LiveMlStudioWorkspace() {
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
    activeDataset, activeReadiness,
    activeRevisionId,
    activeMappingApproval,
    activeModel,
    setActiveModel,
    lastActivation,
    setLastActivation,
    predictionRevisionId,
    setPredictionRevisionId,
    predictionMappingApproval,
    setPredictionMappingApproval,
    activePrediction,
    setActivePrediction,
    upsertTrackedJob,
    refreshSession,
    handleUnauthorized,
    journeyRefs,
    updateJourneyRefs,
  } = useLiveApi();

  const isAr = locale === 'ar';
  const [completedRevision,setCompletedRevision]=useState('');
  const [activeTab, setActiveTab] = useState('training');

  // Training inputs
  const [trainRevisionId, setTrainRevisionId] = useState(() => activeRevisionId || journeyRefs.revisionId || '');
  const [trainMappingId, setTrainMappingId] = useState(
    () => activeMappingApproval?.approval_id || journeyRefs.mappingApprovalId || '',
  );
  const [modelIdInput, setModelIdInput] = useState(() => activeModel?.model_id || journeyRefs.modelId || '');

  // Activation inputs (explicit human decision — operation_id MUST be a UUID, expected_generation is 0)
  const [activationOpId, setActivationOpId] = useState(() => createUuid());
  const [expectedGeneration, setExpectedGeneration] = useState('0');
  const [activationReason, setActivationReason] = useState('');

  // Prediction CSV upload + mapping inputs
  const predFileRef = useRef<HTMLInputElement | null>(null);
  const [predFile, setPredFile] = useState<File | null>(null);
  const [predColumns, setPredColumns] = useState<string[]>([]);
  const [hints,setHints]=useState<{candidates:NonNullable<LiveDataset['review_candidates']>;memory:Record<string,string>;previous:Record<string,string>;fields:Record<string,string>;units:Record<string,string>;required:string[]}>({candidates:{},memory:{},previous:{},fields:{},units:{},required:[]});
  const [predTargets,setPredTargets] = useState<Record<string,string>>({});
  const [predUnits, setPredUnits] = useState<Record<string, string>>({});
  const [predUploadKey, setPredUploadKey] = useState(() => createIdempotencyKey('pred-upload'));
  const [predMappingIdInput, setPredMappingIdInput] = useState(
    () => predictionMappingApproval?.approval_id || journeyRefs.predictionMappingApprovalId || '',
  );
  const [predictionLookupId, setPredictionLookupId] = useState(
    () => activePrediction?.prediction_id || journeyRefs.predictionId || '',
  );

  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [jobStateBadge, setJobStateBadge] = useState<string | null>(null);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [liveStatus, setLiveStatus] = useState<string | null>(null);

  useEffect(() => {
    if (activeRevisionId && !trainRevisionId) setTrainRevisionId(activeRevisionId);
  }, [activeRevisionId, trainRevisionId]);

  useEffect(() => {
    if (activeMappingApproval?.approval_id && !trainMappingId) {
      setTrainMappingId(activeMappingApproval.approval_id);
    }
  }, [activeMappingApproval, trainMappingId]);

  useEffect(() => {
    if (activeModel?.model_id) setModelIdInput(activeModel.model_id);
  }, [activeModel]);

  const activeTask = scientificTasks.find((tk) => tk.task_id === activeTaskId && (!science || tk.process==='bakery'));
  const processCode = activeTask?.process ?? 'bakery';

  const predOptions = activeTask?.mapping_targets ?? {};
  const predMapped = predColumns.map(c => Object.hasOwn(predTargets,c)?predTargets[c]!:c);
  const predComplete = (!science || (hints.required.length>0 && !missingFields(hints.required,predMapped).length)) && new Set(predMapped).size === predColumns.length &&
    predMapped.every((t,i) => Object.hasOwn(predOptions,t) && t !== 'waste_quantity_kg' && t !== 'actual_yield_pct' &&
      acceptsUnit(predOptions[t],predUnits[predColumns[i]!]));
  const handleLoadModel = async (targetId: string) => {
    if (!session || !activeOrgId || !activeFactoryId || !targetId.trim()) return;
    setBusyAction('load-model');
    setLiveError(null);
    try {
      const info = await taqamindApi.getModel(activeOrgId, activeFactoryId, targetId.trim(), handleUnauthorized);
      setActiveModel(info);
      setModelIdInput(info.model_id);
      updateJourneyRefs({ modelId: info.model_id });
      setLiveStatus(
        `Loaded model ${info.model_id} (status: ${info.model_status ?? 'unknown'}, qualification: ${info.qualification}).`,
      );
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Load model failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Failed to fetch model details.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleTrainModel = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !trainRevisionId.trim() || !trainMappingId.trim()) return;
    setBusyAction('train');
    setLiveError(null);
    setLiveStatus(null);
    setJobStateBadge('queued');
    try {
      const submitted = await taqamindApi.submitJob(
        activeOrgId,
        activeFactoryId,
        {
          kind: 'training',
          task_id: science?'pre_production_waste_kg':activeTaskId,
          dataset_revision_id: trainRevisionId.trim(),
          mapping_approval_id: trainMappingId.trim(),
        },
        session.csrf_token,
        createIdempotencyKey('train'),
        handleUnauthorized,
      );
      upsertTrackedJob(submitted, { kind: 'training', task_id: activeTaskId });
      setJobStateBadge(submitted.state);

      const finalJob = await taqamindApi.pollJobUntilTerminal(
        activeOrgId,
        activeFactoryId,
        submitted.job_id,
        (j) => {
          upsertTrackedJob(j, { kind: 'training', task_id: activeTaskId });
          setJobStateBadge(j.state);
        },
        handleUnauthorized,
      );

      if (finalJob.state === 'succeeded') {
        const modelLink = findResultByKind(finalJob.results, 'model_version');
        const resolvedModelId = modelLink?.result_id ?? finalJob.result_id;
        if (!resolvedModelId) {
          setLiveError(`Training job ${finalJob.job_id} succeeded without a model_version result link.`);
          return;
        }
        const info = await taqamindApi.getModel(activeOrgId, activeFactoryId, resolvedModelId, handleUnauthorized);
        setActiveModel(info);
        setModelIdInput(info.model_id);
        setActivationOpId(createUuid());
        updateJourneyRefs({ modelId: info.model_id });
        setLiveStatus(
          `Training job ${finalJob.job_id} succeeded — model ${info.model_id} (${info.model_status ?? 'candidate'}, ${info.qualification}). Separate authorized human activation required before prediction.`,
        );
        if(science){setCompletedRevision(trainRevisionId);setNotice(tLab('اكتمل التدريب. النتائج متاحة للمراجعة.','Training complete. Evaluation available for review.'));updateReport(info.model_id)}
        setActiveTab('activation');
      } else {
        setLiveError(`Training job ${finalJob.job_id} ended with state: ${finalJob.state}.`);
      }
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Training failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Training job execution failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleActivateModel = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !modelIdInput.trim()) return;
    setBusyAction('activate');
    setLiveError(null);
    setLiveStatus(null);
    try {
      const activation = await taqamindApi.activateModel(
        activeOrgId,
        activeFactoryId,
        modelIdInput.trim(),
        {
          operation_id: activationOpId.trim() || createUuid(),
          expected_generation: 0,
          reason: activationReason.trim() || 'Authorized human model activation',
        },
        session.csrf_token,
        handleUnauthorized,
      );
      setLastActivation(activation);
      const refreshed = await taqamindApi.getModel(
        activeOrgId,
        activeFactoryId,
        modelIdInput.trim(),
        handleUnauthorized,
      );
      setActiveModel(refreshed);
      updateJourneyRefs({ modelId: refreshed.model_id });
      setLiveStatus(
        `Model ${activation.model_id} activated (transition_id: ${activation.transition_id}, active_generation: ${activation.active_generation}, replayed: ${String(activation.replayed)}).`,
      );
      if(science){setNotice(tLab('تم تفعيل النموذج.','Model activated.'));updateReport(activation.model_id)}
      setActiveTab('predictions');
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Activation failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Model activation failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handlePredFileSelect = (file: File) => {
    if (!(academic || science) || busyAction) return;
    const problem = csvProblem(file);
    setPredFile(problem ? null : file);
    setPredUploadKey(createIdempotencyKey('pred-upload'));
    setLiveError(problem);
    setPredColumns([]);
    setPredictionRevisionId('');
    setPredMappingIdInput('');
    setPredictionMappingApproval(null);
  };

  const handleUploadPredictionCsv = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !predFile || !(academic || science) || !modelIdInput.trim()) return;
    setBusyAction('pred-upload');
    setLiveError(null);
    setLiveStatus(null);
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
          taskId: science?"pre_production_waste_kg":activeTaskId,
          processCode,
          syntheticReference: academic,
          purpose: 'prediction',
          modelId: modelIdInput.trim(),
          filename: predFile.name,
          csvText: predFile,
          csrfToken: current.csrf_token,
          idempotencyKey: predUploadKey,
        },
        handleUnauthorized,
      );
      const fields = uploaded.source_columns ?? [];
      setPredColumns(fields); setPredTargets(uploaded.mapping_suggestions ?? {});
      setHints({candidates:uploaded.review_candidates??{},memory:uploaded.mapping_memory??{},previous:uploaded.previous_units??{},fields:uploaded.mapping_suggestions??{},units:uploaded.unit_suggestions??{},required:uploaded.required_mapping_fields??[]});
      setPredUnits(science ? uploaded.unit_suggestions??{} : Object.fromEntries(fields.filter(c => Object.hasOwn(PREDICTION_UNIT_DEFAULTS,c)).map(c => [c,PREDICTION_UNIT_DEFAULTS[c]!])));
      setPredictionRevisionId(uploaded.latest_revision_id);
      setPredictionMappingApproval(null);
      setPredMappingIdInput('');
      updateJourneyRefs({
        predictionDatasetId: uploaded.dataset_id,
        predictionRevisionId: uploaded.latest_revision_id,
      });
      setLiveStatus(`Uploaded prediction CSV (revision ${uploaded.latest_revision_id}). Approve prediction mapping next.`);
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Prediction CSV upload failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Prediction CSV upload failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleApprovePredictionMapping = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !predictionRevisionId) return;
    setBusyAction('pred-mapping');
    setLiveError(null);
    setLiveStatus(null);
    try {
      const cols = predColumns;
      if (!cols.length || !(academic || science) || (science && !predComplete)) return;
      const decision = await taqamindApi.approveDatasetMapping(
        activeOrgId,
        activeFactoryId,
        predictionRevisionId,
        {
          confirmed_source_columns: cols,
          column_overrides: Object.fromEntries(Object.entries(predTargets).filter(([k,v])=>v && k!==v)),
          source_units: Object.fromEntries(Object.entries(predUnits).filter(([,v])=>v.trim())),
        },
        session.csrf_token,
        handleUnauthorized,
      );
      setPredictionMappingApproval(decision);
      setPredMappingIdInput(decision.approval_id);
      updateJourneyRefs({ predictionMappingApprovalId: decision.approval_id });
      setLiveStatus(`Prediction mapping approved (${decision.approval_id}). Ready to run live prediction job.`);
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Prediction mapping failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Prediction mapping approval failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunPrediction = async () => {
    if (!session || !activeOrgId || !activeFactoryId || !modelIdInput.trim() || !predictionRevisionId || !predMappingIdInput.trim()) {
      return;
    }
    setBusyAction('predict');
    setLiveError(null);
    setLiveStatus(null);
    setJobStateBadge('queued');
    try {
      const submitted = await taqamindApi.submitJob(
        activeOrgId,
        activeFactoryId,
        {
          kind: 'prediction',
          task_id: science?'pre_production_waste_kg':activeTaskId,
          model_id: modelIdInput.trim(),
          dataset_revision_id: predictionRevisionId,
          mapping_approval_id: predMappingIdInput.trim(),
        },
        session.csrf_token,
        createIdempotencyKey('predict'),
        handleUnauthorized,
      );
      upsertTrackedJob(submitted, { kind: 'prediction', task_id: activeTaskId });
      setJobStateBadge(submitted.state);

      const finalJob = await taqamindApi.pollJobUntilTerminal(
        activeOrgId,
        activeFactoryId,
        submitted.job_id,
        (j) => {
          upsertTrackedJob(j, { kind: 'prediction', task_id: activeTaskId });
          setJobStateBadge(j.state);
        },
        handleUnauthorized,
      );

      if (finalJob.state === 'succeeded') {
        const predLink = findResultByKind(finalJob.results, 'prediction_execution');
        const predId = predLink?.result_id ?? finalJob.result_id;
        if (!predId) {
          setLiveError(`Prediction job ${finalJob.job_id} succeeded without prediction_execution result link.`);
          return;
        }
        const result = await taqamindApi.getPrediction(
          activeOrgId,
          activeFactoryId,
          predId,
          { limit: 50 },
          handleUnauthorized,
        );
        if(science){
          setPredictionStep(false);setPredColumns([]);setPredMappingIdInput('');setPredFile(null);
          setNotice(tLab('تم نشر التنبؤ وحفظه.','Prediction published and saved.'));
          updateReport(modelIdInput,predId)
        }
        setActivePrediction(result);
        updateJourneyRefs({ predictionId: result.prediction_id });
        const abstainedCount = result.rows.filter((r) => r.value === null).length;
        setLiveStatus(
          `Prediction ${result.prediction_id} completed (${result.rows.length} rows on page, ${abstainedCount} abstained as SQL NULL).`,
        );
      } else {
        setLiveError(`Prediction job ${finalJob.job_id} ended with state: ${finalJob.state}.`);
      }
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Prediction failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Prediction execution failed.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleLoadPrediction = async (targetId: string) => {
    if (!session || !activeOrgId || !activeFactoryId || !targetId.trim()) return;
    setBusyAction('load-pred');
    setLiveError(null);
    setLiveStatus(null);
    try {
      const result = await taqamindApi.getPrediction(
        activeOrgId,
        activeFactoryId,
        targetId.trim(),
        { limit: 50 },
        handleUnauthorized,
      );
      setActivePrediction(result);
      setPredictionLookupId(result.prediction_id);
      updateJourneyRefs({ predictionId: result.prediction_id });
      const abstainedCount = result.rows.filter((r) => r.value === null).length;
      setLiveStatus(
        `Retrieved persisted prediction ${result.prediction_id} (${result.rows.length} rows, ${abstainedCount} SQL NULL abstentions).`,
      );
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Load prediction failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      } else {
        setLiveError('Failed to retrieve prediction.');
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleLoadNextPredictionPage = async () => {
    if (!activePrediction?.next_cursor || !activeOrgId || !activeFactoryId) return;
    setBusyAction('pred-page');
    setLiveError(null);
    try {
      const next = await taqamindApi.getPrediction(
        activeOrgId,
        activeFactoryId,
        activePrediction.prediction_id,
        { cursor: activePrediction.next_cursor, limit: 50 },
        handleUnauthorized,
      );
      setActivePrediction(next);
    } catch (err) {
      if (err instanceof TaqaMindApiError) {
        setLiveError(`Pagination failed — HTTP ${err.status} (${err.code}): ${err.detail}`);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const draft=useBakerySession();
  const [query,setQuery]=useState({model:draft?.selection.model??'',run:draft?.selection.run??'',seq:0});
  const [report,setReport]=useState<BakeryReport|null>(null);
  const [loading,setLoading]=useState(true);
  const [reportError,setReportError]=useState(false);
  const [reviewed,setReviewed]=useState(false);
  const [notice,setNotice]=useState('');
  const [predictionStep,setPredictionStep]=useState(false);
  const tLab=(ar:string,en:string)=>isAr?ar:en;
  const updateReport=(model='',run='')=>{
    setLoading(true);setLiveError(null);setReviewed(false);setActivationReason('');
    setQuery(prev=>({model,run,seq:prev.seq+1}));
  };
  useEffect(()=>{
    if(!science || !activeOrgId || !activeFactoryId || !session) return;
    let ignore=false;
    taqamindApi.bakeryReport(activeOrgId,activeFactoryId,query.model,query.run,handleUnauthorized).then(next=>{
      if(ignore)return;
      setReport(next);setReportError(false);setModelIdInput(next.selected??'');
    }).catch(()=>{if(!ignore){setReport(null);setReportError(true)}}).finally(()=>{if(!ignore)setLoading(false)});
    return ()=>{ignore=true};
  },[query,activeOrgId,activeFactoryId,session,handleUnauthorized]);

  useEffect(()=>{
    if(science&&report&&!loading&&!reportError&&draft)draft.choose(report.selected??'',report.prediction??'');
  },[draft,loading,report,reportError]);
  if(science){
    const d=report;
    const selected=d?.versions.find(v=>v.id===d.selected);
    const live=d?.versions.find(v=>v.active);
    const locked=busyAction!==null||loading;
    const ready=activeReadiness && activeReadiness.assessed_revision_id===activeRevisionId &&
      activeReadiness.engine_status!=='blocked' && activeMappingApproval?.revision_id===activeRevisionId;
    const resetFlow=()=>{
      setPredictionStep(false);setPredFile(null);setPredColumns([]);setPredMappingIdInput('');
      setActivationOpId(createUuid());setNotice('');
    };
    const message=liveError?.includes('409')?tLab('تغيّرت الحالة أو سبق استخدام الملف. حدّث النتائج قبل إعادة المحاولة.','The state changed or this file was already used. Refresh before retrying.'):
      liveError?.includes('404')||liveError?.includes('403')?tLab('راجع صلاحيات الحساب والمصنع والنموذج النشط.','Check your account permissions, factory and active model.'):
      liveError?.includes('422')?tLab('راجع الوحدات ووقت الإنتاج ورقم كل دفعة. احذف الدفعات المكررة وعمود الفاقد.','Check units, batch IDs and production times. Remove duplicate batches and the waste column.'):liveError;
    return <div className="bk-lab" data-testid="live-ml-workspace">
      <header className="bk-panel">
        <div className="bk-line"><div>
          <p>{activeFactory?.name} / {tLab('مخبوزات · تقييم محلي','Bakery · Local evaluation')}</p>
          <h1>{tLab('توقّع فاقد الإنتاج','Production waste forecast')}</h1>
        </div>
        <Button disabled={locked} onClick={()=>{resetFlow();updateReport()}} data-testid="refresh-models">{tLab('تحديث الحالة','Refresh status')}</Button></div>
        {d?.prediction&&selected?.active&&!predictionStep&&!loading&&<a href="#decision">{tLab('فحص مؤشرات الفاقد ↓','Inspect waste indicators ↓')}</a>}
        {d&&<div className="bk-line">
          <span>{session?.display_name} · {d.can_run&&d.can_review?tLab('تدريب وتفعيل وتنبؤ','Train, activate & predict'):d.can_run?tLab('تدريب وتنبؤ','Training & prediction'):d.can_review?tLab('مراجعة مستقلة','Independent review'):tLab('عرض فقط','Read only')}</span>
          {selected&&<label>{tLab('النموذج','Model')}
            <select data-testid="model-picker" value={selected.id} disabled={locked} onChange={e=>{resetFlow();updateReport(e.target.value)}}>
              {d.versions.map(v=><option key={v.id} value={v.id}>{tLab('فاقد المخبز · إصدار ','Bakery waste · v')}{v.number} · {v.active?tLab('نشط','Active'):live?tLab('غير نشط','Inactive'):tLab('بانتظار المراجعة','Awaiting review')}</option>)}
            </select></label>}
        </div>}
        <p>{tLab('للتقييم المحلي فقط. النتائج لا تمنح اعتمادًا صناعيًا.','For local evaluation only. These results do not establish industrial qualification.')}</p>
      </header>
      {d&&activeOrgId&&activeFactoryId&&session&&<FactoryMonitor org={activeOrgId} factory={activeFactoryId} ar={isAr} unauthorized={handleUnauthorized}/>}
      {(loading||busyAction||notice)&&<div role="status" className="bk-highlight" data-testid="live-ml-status">{busyAction?
        (busyAction==='train'?tLab('جارٍ تجهيز البيانات وتدريب النموذج…','Preparing data and training…'):busyAction==='predict'?tLab('جارٍ تنفيذ التنبؤ…','Running prediction…'):tLab('جارٍ التحقق والحفظ…','Verifying and saving…')):
        loading?tLab('جارٍ تحميل النتائج…','Loading results…'):notice}</div>}
      {(liveError||reportError)&&<div className="bk-error" role="alert" data-testid="live-ml-error">{reportError?tLab('تعذّر تحميل بيانات المصنع. حدّث الحالة أو سجّل الدخول مجددًا.','Factory data unavailable. Refresh or sign in again.'):message}</div>}
      {d&&<>
        {d.can_run&&(!selected||ready)&&<section className="bk-panel">
          <h2>{tLab('تدريب نموذج','Train a model')}</h2>
          {ready?<><p>{activeDataset?.filename} · {tLab('اكتمل فحص الجاهزية. التدريب لا يغيّر النموذج النشط.','Readiness passed. Training does not replace the active model.')}</p>
            <Button variant="primary" disabled={locked||!trainRevisionId||!trainMappingId||completedRevision===activeRevisionId}
              data-testid="live-train-submit-btn" onClick={()=>void handleTrainModel()}>{completedRevision===activeRevisionId?tLab('تم التدريب','Training complete'):tLab('ابدأ التدريب','Start training')}</Button></>:
            <><p>{tLab('ارفع سجل الدفعات، وراجع الوحدات، ثم افحص الجاهزية.','Upload batch history, review units and run readiness first.')}</p>
            <Link to="/workspace/datasets">{tLab('تجهيز البيانات','Prepare data')}</Link></>}
        </section>}
        {!selected&&!d.can_run&&<section className="bk-panel">{tLab('لا توجد نماذج للمراجعة بعد. حدّث الحالة بعد انتهاء التدريب.','No models to review yet. Refresh after training finishes.')}</section>}
        {selected&&<div className="bk-grid">
          <div className="grid gap-4">
            <Evaluation data={d} ar={isAr}/>
            {d.can_run&&<Link to="/workspace/datasets">{tLab('فتح بيانات المصنع','Open factory data')}</Link>}
          </div>
          <div className="grid gap-4">
            {!selected.active&&<section className="bk-panel">
              <h2>{tLab('قرار التفعيل','Activation decision')}</h2>
              {selected.reviewable?<>
                <p>{d.can_run?tLab('تقدر تفعّل النموذج بنفس الحساب بعد مراجعة النتيجة. التفعيل الأول فقط، من غير استبدال.','Review the evaluation and activate with this account. First activation only. No replacement.'):tLab('التفعيل الأول فقط. راجع المقارنة قبل اتخاذ القرار. الاستبدال غير متاح هنا.','First activation only. Review the comparison before deciding. Replacement is unavailable here.')}</p>
                <label><input data-testid="review-checked" type="checkbox" checked={reviewed} disabled={locked} onChange={e=>setReviewed(e.target.checked)}/> {tLab('راجعت نتائج الاختبار وحدود الاستخدام المحلي.','I reviewed the test results and local-use limits.')}</label>
                <label>{tLab('ليه اخترت النموذج ده؟','Why choose this model?')}<textarea rows={3} data-testid="live-activate-reason" disabled={locked} maxLength={1024} value={activationReason} onChange={e=>setActivationReason(e.target.value)}/></label>
                <Button variant="primary" data-testid="live-activate-model-btn" disabled={locked||!reviewed||!activationReason.trim()||modelIdInput!==selected.id} onClick={()=>void handleActivateModel()}>{tLab('تفعيل النموذج','Activate model')}</Button>
              </>:<p>{live?tLab('يوجد نموذج نشط بالفعل. اختره لعرض النتائج.','An active version already exists. Select it to see results.'):tLab('النموذج ظاهر تلقائيًا للمراجع المستقل في استوديو التعلم الآلي لنفس المصنع. بعد الموافقة اضغط تحديث الحالة.','The independent reviewer can open ML Studio for this factory to review the model. Refresh status after approval.')}</p>}
            </section>}
            {selected.active&&d.can_run&&<section className="bk-panel">
              <div className="bk-line"><h2>{tLab('توقّع الفاقد قبل الإنتاج','Estimate waste before production')}</h2>
                {!predictionStep&&d.prediction&&d.can_run&&<a href="#batch-performance">{tLab('متابعة الفاقد الفعلي','Track actual waste')}</a>}{!predictionStep&&<Button variant="primary" disabled={locked} data-testid="new-prediction" onClick={()=>setPredictionStep(true)}>{tLab('تنبؤ جديد','New prediction')}</Button>}</div>
              <p>{tLab('ارفع من دفعة إلى ١٠٠ دفعة بنفس أعمدة التدريب ما عدا الفاقد. لكل دفعة جديدة اكتب رقمها الفعلي ووقت الإنتاج المخطط. تقدر تضيف دفعات سابقة للمقارنة.','Upload 1 to 100 batches with the training columns except waste. Use each new batch’s own ID and planned time. You can include past batches for comparison.')}</p>
              {predictionStep&&<>
                <label>{tLab('ملف التنبؤ','Prediction CSV')}<input type="file" accept=".csv" data-testid="live-prediction-file-input" disabled={locked} onChange={e=>{const file=e.target.files?.[0];if(file)handlePredFileSelect(file)}}/></label>
                {!predColumns.length?<Button data-testid="live-upload-pred-csv-btn" disabled={locked||!predFile} onClick={()=>void handleUploadPredictionCsv()}>{tLab('رفع الملف','Upload CSV')}</Button>:
                  <><><MappingSummary ar={isAr} prediction columns={predColumns} mapped={predMapped} required={hints.required} options={predOptions} chosen={predUnits}/><UnitHelp ar={isAr} /></>
                  {predColumns.map((c,i)=><MappingRow key={c} ar={isAr} prediction column={c} field={predMapped[i]!} candidate={hints.candidates[c]} memory={hints.memory[c]} previous={hints.previous[c]} unitHint={hints.units[c]} suggested={hints.fields[c]===predMapped[i]}
                    duplicate={predMapped.indexOf(predMapped[i]!)!==predMapped.lastIndexOf(predMapped[i]!)}
                    options={predOptions} value={predUnits[c]??''} disabled={locked}
                    onField={(field,unit)=>{setPredTargets({...predTargets,[c]:field});setPredUnits({...predUnits,[c]:unit??''});setPredMappingIdInput('');setPredictionMappingApproval(null);setLiveError(null)}}
                    onUnit={unit=>{setPredUnits({...predUnits,[c]:unit});setPredMappingIdInput('');setPredictionMappingApproval(null);setLiveError(null)}}/>)}
                    {!predMappingIdInput?<Button data-testid="live-approve-pred-mapping-btn" disabled={locked||!predComplete} onClick={()=>void handleApprovePredictionMapping()}>{tLab('اعتماد الأعمدة والوحدات','Approve mapping and units')}</Button>:
                    <Button variant="primary" data-testid="live-run-prediction-btn" disabled={locked||!predComplete||modelIdInput!==selected.id} onClick={()=>void handleRunPrediction()}>{tLab('تشغيل التنبؤ','Run prediction')}</Button>}
                  </>}
              </>}
            </section>}
            {loading && query.run && <p role="status">{tLab('بنحمّل نتيجة العملية المختارة…','Loading the selected forecast…')}</p>}
            {d.prediction&&!predictionStep&&!loading&&(!query.run||query.run===d.prediction)&&<Results data={d} ar={isAr} disabled={locked} choose={run=>{setNotice('');updateReport(selected.id,run)}}/>}
            {d.prediction && d.can_run && !predictionStep && !loading && session && activeOrgId && activeFactoryId && (!query.run || query.run===d.prediction) &&
              <Performance key={[activeOrgId,activeFactoryId,selected.id,d.prediction].join(':')} org={activeOrgId} factory={activeFactoryId} model={selected.id} prediction={d.prediction} csrf={session.csrf_token} unauthorized={handleUnauthorized} ar={isAr}/>}
            {selected.active&&!d.can_run&&!d.prediction&&<section className="bk-panel">{tLab('النموذج نشط. يرفع المحلل ملف التنبؤ من حسابه.','Model active. The analyst can now upload the prediction file.')}</section>}
          </div>
        </div>}
        {selected?.active&&d.prediction&&!predictionStep&&!loading&&(!query.run||query.run===d.prediction)&&
          <DecisionPanel page="ml" key={d.prediction} data={d} ar={isAr}/>}
        <details><summary>{tLab('المراجع التقنية','Technical references')}</summary>
          <div dir="ltr">Model ID · {d.selected??'—'}<br/>Prediction ID · {d.prediction??'—'}<br/>Revision · {activeRevisionId||'—'}</div>
        </details>
      </>}
    </div>;
  }
  return (
    <div className="space-y-5 tm-enter" data-testid="live-ml-workspace">
      <MediaPosterSlot kind="food_beverage" alt={t('nav.ml')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="info" label={isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'اتصال حي · مخبز محلي' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Live API · Local Bakery' : 'Live API · Synthetic')} />
              {activeFactory && <StatusBadge tone="neutral" label={activeFactory.name} />}
              {jobStateBadge && <StatusBadge tone="info" label={`job: ${jobStateBadge}`} />}
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'استوديو التعلم الآلي (اتصال حي)' : 'Machine Learning Studio'}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'تدريب النماذج، تفعيل النموذج بموافقة بشرية منفصلة، والتنبؤ مع حفظ الامتناع (SQL NULL) لسجلات تاريخية فقط.'
                : 'Live training, explicit separate-human model activation, and paginated predictions preserving SQL NULL abstentions (historical record IDs only).'}
            </p>
          </div>
          {activePrediction && (
            <Button variant="primary" size="sm" onClick={() => void navigate('/workspace/analytics')} data-testid="live-proceed-to-ba-btn">
              <span>{isAr ? 'الانتقال لتحليلات الأعمال' : 'Continue to Business Analytics'}</span>
              <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
            </Button>
          )}
        </div>
      </MediaPosterSlot>

      {liveError && (
        <div
          role="alert"
          data-testid="live-ml-error"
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

      {liveStatus && (
        <div
          role="status"
          data-testid="live-ml-status"
          className="flex items-start gap-2 rounded-[var(--radius-btn)] border p-3 text-xs"
          style={{
            backgroundColor: 'var(--status-info-bg)',
            borderColor: 'var(--status-info-border)',
            color: 'var(--text-primary)',
          }}
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-info)' }} aria-hidden="true" />
          <span>{liveStatus}</span>
        </div>
      )}

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList ariaLabel="Live ML Studio tabs">
          <TabsTrigger value="training" data-testid="ml-tab-training">1. Training</TabsTrigger>
          <TabsTrigger value="activation" data-testid="ml-tab-activation">2. Human Activation</TabsTrigger>
          <TabsTrigger value="predictions" data-testid="ml-tab-predictions">3. Prediction &amp; Abstention</TabsTrigger>
        </TabsList>

        <TabsContent value="training" className="space-y-4">
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
            <Card className="xl:col-span-5">
              <CardHeader>
                <div>
                  <CardTitle>Submit Live Training Job</CardTitle>
                  <CardDescription>POST /jobs (kind: &quot;training&quot;) → poll → GET /models/&#123;id&#125;</CardDescription>
                </div>
                <BrainCircuit className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="space-y-1">
                  <label htmlFor="train-task-id" className="font-medium">Task ID</label>
                  <input
                    id="train-task-id"
                    value={activeTaskId}
                    readOnly
                    className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs opacity-80"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="train-rev-id" className="font-medium">Dataset Revision ID</label>
                  <input
                    id="train-rev-id"
                    data-testid="live-train-revision-input"
                    value={trainRevisionId}
                    onChange={(e) => setTrainRevisionId(e.target.value)}
                    placeholder="UUID from Data Workspace"
                    className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="train-map-id" className="font-medium">Mapping Approval ID</label>
                  <input
                    id="train-map-id"
                    data-testid="live-train-mapping-input"
                    value={trainMappingId}
                    onChange={(e) => setTrainMappingId(e.target.value)}
                    placeholder="approval_id from Data Workspace"
                    className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
                <Button
                  variant="primary"
                  size="md"
                  className="w-full"
                  disabled={!session || !trainRevisionId.trim() || !trainMappingId.trim() || busyAction !== null}
                  onClick={() => void handleTrainModel()}
                  data-testid="live-train-submit-btn"
                >
                  <Play className="h-4 w-4" aria-hidden="true" />
                  <span>{busyAction === 'train' ? `Training (${jobStateBadge ?? 'queued'})...` : 'Submit Training Job'}</span>
                </Button>
              </CardContent>
            </Card>

            <Card className="xl:col-span-7">
              <CardHeader>
                <div>
                  <CardTitle>Committed Model Metadata</CardTitle>
                  <CardDescription>Local evaluation only. Independent review required.</CardDescription>
                </div>
                <FlaskConical className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
              </CardHeader>
              <CardContent className="space-y-4 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    aria-label="Inspect model ID"
                    data-testid="live-model-lookup-input"
                    value={modelIdInput}
                    onChange={(e) => setModelIdInput(e.target.value)}
                    placeholder="Enter existing model_id UUID to load..."
                    className="h-9 flex-1 rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={!session || !modelIdInput.trim() || busyAction !== null}
                    onClick={() => void handleLoadModel(modelIdInput)}
                    data-testid="live-load-model-btn"
                  >
                    Load Model
                  </Button>
                </div>

                {activeModel ? (
                  <div
                    data-testid="live-model-card"
                    className="rounded-[var(--radius-btn)] border p-4 space-y-2.5"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono font-bold text-sm">{activeModel.model_id}</span>
                      <div className="flex items-center gap-2">
                        <StatusBadge
                          tone={activeModel.model_status === 'active' ? 'success' : 'warning'}
                          label={`model_status: ${activeModel.model_status}`}
                        />
                        <StatusBadge tone="info" label={activeModel.qualification} />
                      </div>
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                      <div>task_id: {activeModel.task_id}</div>
                      <div>contract_fp: {activeModel.contract_fingerprint.slice(0, 16)}…</div>
                      <div>storage_mode: {activeModel.mode} (adapter only)</div>
                      <div>qualification: {activeModel.qualification}</div>
                    </div>
                  </div>
                ) : (
                  <p style={{ color: 'var(--text-secondary)' }}>
                    Submit a live training job or enter an existing <BidiValue mono>model_id</BidiValue> above.
                  </p>
                )}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="activation" className="space-y-4">
          <Card>
            <CardHeader>
              <div>
                <CardTitle>Explicit Authorized Human Model Activation</CardTitle>
                <CardDescription>
                  POST /models/&#123;model_id&#125;/activation — requires separate authorized human reviewer approval (never automatic).
                </CardDescription>
              </div>
              <ShieldCheck className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
            </CardHeader>
            <CardContent className="space-y-4 text-xs">
              <div
                className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-btn)] border p-3"
                style={{ backgroundColor: 'var(--status-warning-bg)', borderColor: 'var(--status-warning-border)' }}
              >
                <span>
                  Currently signed in as <strong>{session?.display_name ?? 'Unauthenticated'}</strong>. An independent reviewer must inspect the model and approve only the first activation (generation 0). Use a separate browser profile.
                </span>
                <Link
                  to="/login?next=/workspace/ml"
                  className="font-semibold underline"
                  style={{ color: 'var(--brand-text)' }}
                >
                  Switch user / Reviewer login
                </Link>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <label htmlFor="act-model-id" className="font-medium">Model ID</label>
                  <input
                    id="act-model-id"
                    data-testid="live-activate-model-id"
                    value={modelIdInput}
                    onChange={(e) => setModelIdInput(e.target.value)}
                    className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="act-op-id" className="font-medium">Operation ID (Idempotent)</label>
                  <input
                    id="act-op-id"
                    data-testid="live-activate-operation-id"
                    value={activationOpId}
                    onChange={(e) => setActivationOpId(e.target.value)}
                    className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="act-gen" className="font-medium">Expected Generation</label>
                  <input
                    id="act-gen"
                    type="number"
                    min={0}
                    data-testid="live-activate-expected-gen"
                    value={expectedGeneration}
                    onChange={(e) => setExpectedGeneration(e.target.value)}
                    className="h-9 w-full rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="act-reason" className="font-medium">Human Review Reason</label>
                  <input
                    id="act-reason"
                    data-testid="live-activate-reason"
                    value={activationReason}
                    onChange={(e) => setActivationReason(e.target.value)}
                    className="h-9 w-full rounded-[var(--radius-btn)] border px-3 text-xs"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                  />
                </div>
              </div>

              <Button
                variant="primary"
                size="md"
                disabled={!session || !activationReason.trim() || !modelIdInput.trim() || busyAction !== null}
                onClick={() => void handleActivateModel()}
                data-testid="live-activate-model-btn"
              >
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                <span>{busyAction === 'activate' ? 'Activating...' : 'Activate Model (Authorized Human Decision)'}</span>
              </Button>

              {lastActivation && (
                <div
                  data-testid="live-activation-result"
                  className="rounded-[var(--radius-btn)] border p-3.5 font-mono text-[11px] space-y-1"
                  style={{ backgroundColor: 'var(--status-success-bg)', borderColor: 'var(--status-success-border)' }}
                >
                  <div className="font-bold">Model Activation Committed</div>
                  <div>transition_id: {lastActivation.transition_id}</div>
                  <div>model_id: {lastActivation.model_id} · active_generation: {lastActivation.active_generation}</div>
                  <div>replayed: {String(lastActivation.replayed)} · comparison_sha256: {lastActivation.comparison_sha256}</div>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="predictions" className="space-y-4">
          <Card>
            <CardHeader>
              <div>
                <CardTitle>Run Live Prediction (Historical Record IDs Only)</CardTitle>
                <CardDescription>
                  Upload prediction CSV (purpose=prediction, active model_id, known batches only), approve mapping, submit prediction job, and inspect paginated results. Novel-observation forecasting is unsupported.
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent className="space-y-4 text-xs">
              <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                <div className="rounded-[var(--radius-btn)] border p-3 space-y-2.5" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div className="font-semibold">{(academic || science) ? 'Step A: Upload Prediction CSV' : 'Customer prediction unavailable'}</div>
                  <input
                    ref={predFileRef} disabled={!(academic || science)}
                    type="file"
                    accept=".csv,text/csv"
                    data-testid="live-prediction-file-input"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) handlePredFileSelect(f);
                    }}
                    className="sr-only"
                    aria-label="Choose prediction CSV file"
                  />
                  <div className="truncate font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                    {predFile ? predFile.name : 'No prediction CSV selected'}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button disabled={!(academic || science)} variant="secondary" size="sm" onClick={() => predFileRef.current?.click()} data-testid="live-choose-pred-csv-btn">
                      <FileSpreadsheet className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Choose CSV</span>
                    </Button>
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={!(academic || science) || !session || !predFile || !modelIdInput.trim() || busyAction !== null}
                      onClick={() => void handleUploadPredictionCsv()}
                      data-testid="live-upload-pred-csv-btn"
                    >
                      <UploadCloud className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{busyAction === 'pred-upload' ? 'Uploading...' : 'Upload'}</span>
                    </Button>
                  </div>
                  {predictionRevisionId && (
                    <div className="font-mono text-[10.5px] break-all" style={{ color: 'var(--status-success)' }}>
                      rev: {predictionRevisionId}
                    </div>
                  )}
                </div>

                <div className="rounded-[var(--radius-btn)] border p-3 space-y-2.5" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div className="font-semibold">Step B: Approve Prediction Mapping</div>
                  {science && predColumns.length>0 && <><MappingSummary ar={isAr} prediction columns={predColumns} mapped={predMapped} required={hints.required} options={predOptions} chosen={predUnits}/><UnitHelp ar={isAr} /></>}
                  {science && predColumns.map((c,i)=>
                    <MappingRow key={c} ar={isAr} prediction column={c} field={predMapped[i]!} candidate={hints.candidates[c]} memory={hints.memory[c]} previous={hints.previous[c]} unitHint={hints.units[c]} suggested={hints.fields[c]===predMapped[i]}
                      duplicate={predMapped.indexOf(predMapped[i]!)!==predMapped.lastIndexOf(predMapped[i]!)}
                      options={predOptions} value={predUnits[c]??''} disabled={!!busyAction}
                      onField={(field,unit)=>{setPredTargets({...predTargets,[c]:field});setPredUnits({...predUnits,[c]:unit??''});setPredMappingIdInput('');setPredictionMappingApproval(null);setLiveError(null)}}
                      onUnit={unit=>{setPredUnits({...predUnits,[c]:unit});setPredMappingIdInput('');setPredictionMappingApproval(null);setLiveError(null)}}/>
                  )}
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={!(academic || science) || (science && !predComplete) || !predColumns.length || !session || !predictionRevisionId || busyAction !== null}
                    onClick={() => void handleApprovePredictionMapping()}
                    data-testid="live-approve-pred-mapping-btn"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{busyAction === 'pred-mapping' ? 'Approving...' : 'Approve Mapping'}</span>
                  </Button>
                  {predMappingIdInput && (
                    <div className="font-mono text-[10.5px] break-all" style={{ color: 'var(--status-success)' }}>
                      approval: {predMappingIdInput}
                    </div>
                  )}
                </div>

                <div className="rounded-[var(--radius-btn)] border p-3 space-y-2.5" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
                  <div className="font-semibold">Step C: Submit Prediction Job</div>
                  <div className="font-mono text-[10.5px] break-all" style={{ color: 'var(--text-secondary)' }}>
                    model: {modelIdInput || '—'}
                  </div>
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={!(academic || science) || !session || !modelIdInput.trim() || !predictionRevisionId || !predMappingIdInput.trim() || busyAction !== null}
                    onClick={() => void handleRunPrediction()}
                    data-testid="live-run-prediction-btn"
                  >
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{busyAction === 'predict' ? `Running (${jobStateBadge ?? 'queued'})...` : 'Run Prediction'}</span>
                  </Button>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 border-t pt-3" style={{ borderColor: 'var(--border)' }}>
                <input
                  aria-label="Retrieve existing prediction ID"
                  data-testid="live-prediction-lookup-input"
                  value={predictionLookupId}
                  onChange={(e) => setPredictionLookupId(e.target.value)}
                  placeholder="Or retrieve persisted prediction_id UUID via GET /predictions/{id}..."
                  className="h-9 flex-1 min-w-[220px] rounded-[var(--radius-btn)] border px-3 font-mono text-xs"
                  style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)', color: 'var(--text-primary)' }}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!session || !predictionLookupId.trim() || busyAction !== null}
                  onClick={() => void handleLoadPrediction(predictionLookupId)}
                  data-testid="live-prediction-lookup-btn"
                >
                  Retrieve Prediction
                </Button>
              </div>

              {activePrediction && (
                <div className="space-y-3" data-testid="live-prediction-results">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="space-y-0.5">
                      <div className="font-mono font-bold text-xs">
                        prediction_id: {activePrediction.prediction_id}
                      </div>
                      <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                        batch_status: {activePrediction.batch_status} · qualification: {activePrediction.qualification} · rows on page: {activePrediction.rows.length} · abstained (SQL NULL):{' '}
                        {activePrediction.rows.filter((r) => r.value === null).length}
                      </div>
                    </div>
                    {activePrediction.next_cursor && (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={busyAction !== null}
                        onClick={() => void handleLoadNextPredictionPage()}
                        data-testid="live-prediction-next-page-btn"
                      >
                        Load Next Page (next_cursor)
                      </Button>
                    )}
                  </div>

                  <TableContainer ariaLabel="Live prediction output rows">
                    <Table>
                      <TableHead>
                        <tr>
                          <TableHeaderCell>Observation / Row</TableHeaderCell>
                          <TableHeaderCell>Predicted Value</TableHeaderCell>
                          <TableHeaderCell>Abstention / Issue Status</TableHeaderCell>
                        </tr>
                      </TableHead>
                      <TableBody>
                        {activePrediction.rows.map((row, idx) => (
                          <TableRow key={row.observation_id ?? String(row.row_position ?? idx)}>
                            <TableCell>
                              <BidiValue mono>
                                {row.observation_id ?? `row#${String(row.row_position ?? idx)}`}
                              </BidiValue>
                            </TableCell>
                            <TableCell>
                              {row.value === null ? (
                                <BidiValue mono className="font-bold" data-testid={`abstained-row-${String(row.row_position ?? idx)}`}>
                                  null (Abstained)
                                </BidiValue>
                              ) : (
                                <BidiValue mono>
                                  {row.value} {row.unit}
                                </BidiValue>
                              )}
                            </TableCell>
                            <TableCell>
                              {row.value === null ? (
                                <AbstentionBadge label={`Abstained (${row.status})`} />
                              ) : (
                                <StatusBadge tone="success" label={row.status} />
                              )}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}

export function MlStudioPage() {
  const { runtimeMode,activeOrgId,activeFactoryId,session } = useLiveApi();
  if (runtimeMode === 'live') {
    return <LiveMlStudioWorkspace key={[session?.user_id,activeOrgId,activeFactoryId].join('/')} />;
  }
  return <DemoMlStudioWorkspace />;
}

function DemoMlStudioWorkspace() {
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

