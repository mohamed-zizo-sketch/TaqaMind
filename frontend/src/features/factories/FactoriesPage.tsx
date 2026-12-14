import {
  ArrowRight,
  Building2,
  CheckCircle2,
  Clock,
  Database,
  Factory,
  Info,
  Layers,
  Lock,
  RefreshCw,
  Search,
  ShieldCheck,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { getSectorById } from '@/adapters/demo/workspaceFixtures';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { BidiValue } from '@/components/ui/BidiValue';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { Dialog } from '@/components/ui/Dialog';
import { MediaPosterSlot } from '@/components/ui/MediaPosterSlot';
import { Select } from '@/components/ui/Select';
import { StatusBadge } from '@/components/ui/StatusBadge';
import type { FactorySummaryViewModel } from '@/contracts/viewModels';

export function FactoriesPage() {
  const { t } = useTranslation();
  const { locale } = useLocale();
  const { factories, activeFactory, setActiveFactoryId } = useDemoContext();
  const {
    runtimeMode,
    session,
    organizations: liveOrgs,
    activeOrgId,
    setActiveOrgId,
    factories: liveFactories,
    activeFactoryId: liveFactoryId,
    setActiveFactoryId: setLiveFactoryId,
    scientificTasks,
    datasets: liveDatasets,
    refreshScopeData,
  } = useLiveApi();
  const navigate = useNavigate();

  const isAr = locale === 'ar';
  const isLive = runtimeMode === 'live';
  const [query, setQuery] = useState('');
  const [sectorFilter, setSectorFilter] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [inspectFactory, setInspectFactory] = useState<FactorySummaryViewModel | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  if (isLive) {
    const filteredLive = liveFactories.filter((f) => {
      const q = query.trim().toLowerCase();
      return !q || f.name.toLowerCase().includes(q) || f.factory_id.toLowerCase().includes(q);
    });
    const activeOrg = liveOrgs.find((o) => o.organization_id === activeOrgId) ?? liveOrgs[0];

    return (
      <div className="space-y-5 tm-enter" data-testid="live-factories-page">
        <MediaPosterSlot kind="food_beverage" alt={t('nav.factories')}>
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge tone="info" label={isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'مساحة المخبز' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Bakery workspace' : 'Live API · Synthetic')} />
                {activeOrg && <StatusBadge tone="neutral" label={activeOrg.name} />}
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
                {t('nav.factories')}
              </h1>
              <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
                {isAr
                  ? 'اختار المصنع اللي هتشتغل عليه. لو مصنعك مش موجود، تواصل مع مسؤول المؤسسة.'
                  : 'Choose your factory. If it is missing, ask your organization administrator for access.'}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                size="md"
                disabled={!session || refreshing}
                onClick={() => {
                  setRefreshing(true);
                  void refreshScopeData().finally(() => setRefreshing(false));
                }}
                data-testid="refresh-live-scope"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} aria-hidden="true" />
                <span>{isAr ? 'تحديث القائمة' : 'Refresh list'}</span>
              </Button>

              <Button
                variant="primary"
                size="md"
                disabled
                title={isAr ? 'إنشاء المصانع غير متاح في الملف الأكاديمي' : 'Self-service factory creation is unavailable in academic profile'}
              >
                <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{isAr ? '+ إضافة مصنع (غير متاح)' : '+ Add factory (Unavailable)'}</span>
              </Button>
            </div>
          </div>
        </MediaPosterSlot>

        {/* Live Scope KPIs */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[
            {
              label: isAr ? 'المؤسسات المصرح بها' : 'Authorized Organizations',
              value: String(liveOrgs.length),
              icon: <Building2 className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
            },
            {
              label: isAr ? 'المصانع المصرح بها' : 'Authorized Factories',
              value: String(liveFactories.length),
              icon: <Factory className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
            },
            {
              label: isAr ? 'المهام العلمية المدعومة' : 'Scientific Tasks',
              value: String(scientificTasks.length),
              icon: <ShieldCheck className="h-4 w-4" style={{ color: 'var(--status-info)' }} aria-hidden="true" />,
            },
            {
              label: isAr ? 'مجموعات بيانات المصنع النشط' : 'Active Factory Datasets',
              value: String(liveDatasets.length),
              icon: <Database className="h-4 w-4" style={{ color: 'var(--status-success)' }} aria-hidden="true" />,
            },
          ].map((kpi) => (
            <Card key={kpi.label}>
              <CardContent className="pt-4 pb-4 flex items-center justify-between gap-3">
                <div className="space-y-1">
                  <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                    {kpi.label}
                  </span>
                  <div className="text-2xl font-bold" style={{ color: 'var(--text-primary)' }}>
                    <BidiValue>{kpi.value}</BidiValue>
                  </div>
                </div>
                <span
                  className="flex h-9 w-9 items-center justify-center rounded-[var(--radius-btn)] border"
                  style={{ backgroundColor: 'var(--surface-elevated)', borderColor: 'var(--border)' }}
                >
                  {kpi.icon}
                </span>
              </CardContent>
            </Card>
          ))}
        </div>

        {/* Organization switcher + Filter */}
        <div className="flex flex-wrap items-center gap-3">
          {liveOrgs.length > 0 && (
            <Select
              value={activeOrgId}
              onValueChange={setActiveOrgId}
              ariaLabel={isAr ? 'اختر المؤسسة' : 'Select organization'}
              options={liveOrgs.map((o) => ({
                value: o.organization_id,
                label: `${o.name} (${o.organization_id.slice(0, 8)})`,
              }))}
            />
          )}
          <div className="relative flex-1 min-w-[220px]">
            <Search
              className="pointer-events-none absolute top-1/2 start-3 h-4 w-4 -translate-y-1/2"
              style={{ color: 'var(--text-secondary)' }}
              aria-hidden="true"
            />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={isAr ? 'ابحث باسم المصنع أو المعرف...' : 'Filter authorized factories by name or UUID...'}
              aria-label={isAr ? 'بحث في المصانع' : 'Search factories'}
              className="h-9 w-full rounded-[var(--radius-btn)] border ps-9 pe-3 text-xs"
              style={{
                backgroundColor: 'var(--surface)',
                borderColor: 'var(--border)',
                color: 'var(--text-primary)',
              }}
            />
          </div>
        </div>

        {/* Authorized Live Factory Cards */}
        {filteredLive.length === 0 ? (
          <Card>
            <CardContent className="py-8 text-center text-xs" style={{ color: 'var(--text-secondary)' }}>
              {session
                ? isAr
                  ? 'لا توجد مصانع مصرح بها في هذه المؤسسة.'
                  : 'No authorized factories returned by GET /api/v1/organizations/{organization_id}/factories.'
                : isAr
                  ? 'يرجى تسجيل الدخول لعرض المصانع المصرح بها.'
                  : 'Sign in to load your authorized organizations and factories.'}
            </CardContent>
          </Card>
        ) : (
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
            {filteredLive.map((factory) => {
              const isCurrent = factory.factory_id === liveFactoryId;
              return (
                <Card
                  key={factory.factory_id}
                  data-testid={`live-factory-card-${factory.factory_id}`}
                  className="tm-card-interactive overflow-hidden flex flex-col"
                  style={isCurrent ? { borderColor: 'var(--brand-border)' } : undefined}
                >
                  <div className="relative h-36 overflow-hidden bg-[#0c0e11]">
                    <img
                      src="/media/posters/food-beverage.webp"
                      alt={factory.name}
                      loading="lazy"
                      className="h-full w-full object-cover object-center brightness-[1.08] contrast-[1.08] saturate-[1.12]"
                    />
                    <div
                      aria-hidden="true"
                      className="absolute inset-0"
                      style={{
                        background:
                          'linear-gradient(180deg, rgba(10,12,15,0.22) 0%, transparent 40%, rgba(10,12,15,0.92) 100%)',
                      }}
                    />
                    <div className="absolute top-3 inset-x-3 flex items-center justify-between gap-2">
                      <StatusBadge tone="info" label="Live Backend Scope" />
                      {isCurrent && <StatusBadge tone="success" label={isAr ? 'نشط' : 'Selected'} />}
                    </div>
                    <div className="absolute bottom-3 inset-x-3">
                      <h2 className="text-base font-bold text-white">{factory.name}</h2>
                      <p className="font-mono text-[11px] text-[#d1d5db]">{isAr ? 'معرّف المصنع' : 'Factory ID'} · <bdi>{factory.factory_id}</bdi></p>
                    </div>
                  </div>
                  <CardContent className="flex flex-1 flex-col justify-between gap-4 pt-4">
                    <div className="grid grid-cols-2 gap-2 text-xs">
                      <div
                        className="rounded-[var(--radius-btn)] border p-2.5"
                        style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                      >
                        <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                          Organization ID
                        </div>
                        <div className="mt-1 font-mono text-[11px] truncate" style={{ color: 'var(--text-primary)' }}>
                          {factory.organization_id}
                        </div>
                      </div>
                      <div
                        className="rounded-[var(--radius-btn)] border p-2.5"
                        style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                      >
                        <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                          Qualification
                        </div>
                        <div className="mt-1 font-semibold" style={{ color: 'var(--status-info)' }}>
                          Synthetic Academic
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-1.5">
                      {scientificTasks.map((task) => (
                        <span
                          key={task.task_id}
                          className="rounded-full border px-2.5 py-0.5 font-mono text-[11px]"
                          style={{
                            backgroundColor: 'var(--surface-elevated)',
                            borderColor: 'var(--border)',
                            color: 'var(--text-secondary)',
                          }}
                        >
                          {task.task_id} ({task.process})
                        </span>
                      ))}
                    </div>

                    <div className="flex items-center gap-2 pt-1">
                      <button
                        type="button"
                        data-testid={`select-live-factory-${factory.factory_id}`}
                        onClick={() => {
                          setLiveFactoryId(factory.factory_id);
                          void navigate('/workspace/datasets');
                        }}
                        className="tm-btn-crimson flex h-9 flex-1 items-center justify-center gap-2 rounded-[var(--radius-btn)] text-xs font-semibold cursor-pointer"
                      >
                        <span>{isAr ? 'فتح مساحة البيانات والمهام' : 'Open Data Workspace'}</span>
                        <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                      </button>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => {
                          setLiveFactoryId(factory.factory_id);
                          void navigate('/workspace/overview');
                        }}
                      >
                        {isAr ? 'النظرة العامة' : 'Overview'}
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )}
      </div>
    );
  }

  const filtered = factories.filter((f) => {
    const name = (isAr ? f.nameAr : f.nameEn).toLowerCase();
    const proc = (isAr ? f.processLabelAr : f.processLabelEn).toLowerCase();
    const q = query.trim().toLowerCase();
    const matchesQ = !q || name.includes(q) || proc.includes(q);
    const matchesSector = sectorFilter === 'all' || f.sector === sectorFilter;
    const matchesStatus = statusFilter === 'all' || f.status === statusFilter;
    return matchesQ && matchesSector && matchesStatus;
  });

  const handleOpenWorkspace = (factory: FactorySummaryViewModel) => {
    setActiveFactoryId(factory.factoryId);
    void navigate('/workspace/overview');
  };

  return (
    <div className="space-y-5 tm-enter">
      {/* Industrial Hero Header matching 06-factories.png */}
      <MediaPosterSlot kind={activeFactory.sector} alt={t('nav.factories')}>
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone="brand" label={t('common.demoData')} />
              <StatusBadge tone="info" label={t(`sectors.${activeFactory.sector}`)} />
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {t('nav.factories')}
            </h1>
            <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'إدارة مساحات العمل الصناعية وجاهزية البيانات والمهام العلمية المصرح بها.'
                : 'Manage your scoped industrial workspaces, dataset readiness, and available scientific tasks.'}
            </p>
          </div>

          <Button
            variant="primary"
            size="md"
            disabled
            title={isAr ? 'إنشاء المصانع يتطلب صلاحيات الإدارة الخلفية' : 'Factory creation pending production admin contract'}
          >
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{isAr ? '+ إضافة مصنع (غير متاح)' : '+ Add factory (Unavailable)'}</span>
          </Button>
        </div>
      </MediaPosterSlot>

      {/* 4 Summary KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[
          {
            label: isAr ? 'المصانع' : 'Factories',
            value: String(factories.length),
            icon: <Factory className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
          },
          {
            label: isAr ? 'إجمالي مجموعات البيانات' : 'Total Datasets',
            value: '12',
            icon: <Layers className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
          },
          {
            label: isAr ? 'بيانات جاهزة' : 'Ready Datasets',
            value: '9',
            icon: <CheckCircle2 className="h-4 w-4" style={{ color: 'var(--status-success)' }} aria-hidden="true" />,
          },
          {
            label: isAr ? 'بانتظار الجاهزية' : 'Pending Readiness',
            value: '3',
            icon: <Clock className="h-4 w-4" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />,
          },
        ].map((kpi) => (
          <Card key={kpi.label}>
            <CardContent className="pt-4 pb-4 flex items-center justify-between gap-3">
              <div className="space-y-1">
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                  {kpi.label}
                </span>
                <div className="flex items-center gap-2">
                  <span className="text-2xl font-bold" style={{ color: 'var(--text-primary)' }}>
                    <BidiValue>{kpi.value}</BidiValue>
                  </span>
                  <span
                    className="rounded px-1.5 py-0.5 text-[10px] font-medium"
                    style={{ backgroundColor: 'var(--surface-elevated)', color: 'var(--text-secondary)' }}
                  >
                    {isAr ? 'تجريبي' : 'Demo'}
                  </span>
                </div>
              </div>
              <span
                className="flex h-9 w-9 items-center justify-center rounded-[var(--radius-btn)] border"
                style={{ backgroundColor: 'var(--surface-elevated)', borderColor: 'var(--border)' }}
              >
                {kpi.icon}
              </span>
            </CardContent>
          </Card>
        ))}
      </div>

      {/* Filter & Search Toolbar */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search
            className="pointer-events-none absolute top-1/2 start-3 h-4 w-4 -translate-y-1/2"
            style={{ color: 'var(--text-secondary)' }}
            aria-hidden="true"
          />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={isAr ? 'ابحث باسم المصنع أو العملية...' : 'Search factories by name or process...'}
            aria-label={isAr ? 'بحث في المصانع' : 'Search factories'}
            className="h-9 w-full rounded-[var(--radius-btn)] border ps-9 pe-3 text-xs"
            style={{
              backgroundColor: 'var(--surface)',
              borderColor: 'var(--border)',
              color: 'var(--text-primary)',
            }}
          />
        </div>

        <Select
          value={sectorFilter}
          onValueChange={setSectorFilter}
          ariaLabel={isAr ? 'تصفية حسب القطاع' : 'Filter by sector'}
          options={[
            { value: 'all', label: isAr ? 'القطاع: الكل' : 'Sector: All' },
            { value: 'textile', label: t('sectors.textile') },
            { value: 'iron', label: t('sectors.iron') },
            { value: 'food_beverage', label: t('sectors.food_beverage') },
          ]}
        />

        <Select
          value={statusFilter}
          onValueChange={setStatusFilter}
          ariaLabel={isAr ? 'تصفية حسب الحالة' : 'Filter by status'}
          options={[
            { value: 'all', label: isAr ? 'الحالة: الكل' : 'Status: All' },
            { value: 'active', label: t('status.active') },
            { value: 'pending_readiness', label: t('status.pending_readiness') },
          ]}
        />
      </div>

      {/* Factory Cards Grid matching 06-factories.png */}
      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        {filtered.map((factory) => {
          const sectorMeta = getSectorById(factory.sector);
          const name = isAr ? factory.nameAr : factory.nameEn;
          const process = isAr ? factory.processLabelAr : factory.processLabelEn;
          const isCurrent = factory.factoryId === activeFactory.factoryId;

          return (
            <Card
              key={factory.factoryId}
              className="tm-card-interactive overflow-hidden flex flex-col"
              style={isCurrent ? { borderColor: 'var(--brand-border)' } : undefined}
            >
              <div className="relative h-40 overflow-hidden bg-[#0c0e11]">
                <img
                  src={sectorMeta.poster}
                  alt={name}
                  loading="lazy"
                  className="h-full w-full object-cover object-center brightness-[1.10] contrast-[1.09] saturate-[1.14]"
                />
                <div
                  aria-hidden="true"
                  className="absolute inset-0"
                  style={{
                    background:
                      'linear-gradient(180deg, rgba(10,12,15,0.20) 0%, transparent 40%, rgba(10,12,15,0.88) 100%)',
                  }}
                />
                <div className="absolute top-3 inset-x-3 flex items-center justify-between gap-2">
                  <StatusBadge
                    tone="info"
                    label={isAr ? 'نطاق معاينة' : 'Demo Scope'}
                  />
                  <StatusBadge
                    tone={factory.status === 'active' ? 'success' : 'warning'}
                    label={t(`status.${factory.status}`)}
                  />
                </div>
                <div className="absolute bottom-3 inset-x-3 flex items-end justify-between gap-2">
                  <div>
                    <h2 className="text-base font-bold text-white">{name}</h2>
                    <p className="text-xs text-[#d1d5db]">
                      {t(`sectors.${factory.sector}`)} · {process}
                    </p>
                  </div>
                </div>
              </div>

              <CardContent className="flex flex-1 flex-col justify-between gap-4 pt-4">
                <div className="grid grid-cols-3 gap-2 text-xs">
                  <div
                    className="rounded-[var(--radius-btn)] border p-2.5"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                      {isAr ? 'جاهزية البيانات' : 'Readiness'}
                    </div>
                    <div className="mt-1 font-semibold" style={{ color: 'var(--status-success)' }}>
                      <BidiValue>{factory.readinessRatio}</BidiValue>
                    </div>
                  </div>
                  <div
                    className="rounded-[var(--radius-btn)] border p-2.5"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                      {isAr ? 'الهدر المتوقع' : 'Pred. Waste'}
                    </div>
                    <div className="mt-1 font-semibold" style={{ color: 'var(--text-primary)' }}>
                      <BidiValue>{factory.predictedWasteKg} kg</BidiValue>
                    </div>
                  </div>
                  <div
                    className="rounded-[var(--radius-btn)] border p-2.5"
                    style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
                  >
                    <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                      {isAr ? 'الاستغلال' : 'Utilization'}
                    </div>
                    <div className="mt-1 font-semibold" style={{ color: 'var(--text-primary)' }}>
                      <BidiValue>{factory.utilizationPct}%</BidiValue>
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {(isAr ? sectorMeta.tasksAr : sectorMeta.tasksEn).map((task) => (
                    <span
                      key={task}
                      className="rounded-full border px-2.5 py-0.5 text-[11px]"
                      style={{
                        backgroundColor: 'var(--surface-elevated)',
                        borderColor: 'var(--border)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      {task}
                    </span>
                  ))}
                </div>

                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => handleOpenWorkspace(factory)}
                    className="tm-btn-crimson flex h-9 flex-1 items-center justify-center gap-2 rounded-[var(--radius-btn)] text-xs font-semibold cursor-pointer"
                  >
                    <span>{isAr ? 'فتح مساحة عمل المصنع' : 'Open workspace'}</span>
                    <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                  </button>
                  <Button
                    variant="secondary"
                    size="icon"
                    aria-label={isAr ? `تفاصيل ${name}` : `Details for ${name}`}
                    onClick={() => setInspectFactory(factory)}
                  >
                    <Info className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      {/* Bottom Readiness + Recent Activity Summary */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <Card className="lg:col-span-7">
          <CardHeader>
            <div>
              <CardTitle>{isAr ? 'أحدث نشاط المصانع (تجريبي)' : 'Recent Factory Activity (Demo)'}</CardTitle>
              <CardDescription>
                {isAr ? 'سجل نشاط اصطناعي على مستوى المصانع.' : 'Synthetic readiness and scientific run milestones.'}
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {[
              {
                en: 'Dataset "Production_Batches_Q4" marked as ready — El Nour Knitting Plant (Demo)',
                ar: 'تأهيل مجموعة البيانات "Production_Batches_Q4" — مصنع النور للتريكو (تجريبي)',
                time: '2026-01-28 10:24',
              },
              {
                en: 'Knitting waste analysis completed — Delta Weaving Plant (Demo)',
                ar: 'اكتمال تحليل الهدر التنبؤي — مصنع الدلتا للنسيج (تجريبي)',
                time: '2026-01-28 09:47',
              },
              {
                en: 'Dataset "Quality_Inspection" awaiting unit mapping — Nile Beverage Bottling (Demo)',
                ar: 'مجموعة البيانات "Quality_Inspection" بانتظار ربط الوحدات — مصنع النيل لتعبئة المشروبات',
                time: '2026-01-27 11:05',
              },
            ].map((act, i) => (
              <div
                key={i}
                className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--radius-btn)] border px-3 py-2.5"
                style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}
              >
                <span className="flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
                  <Database className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                  <span>{isAr ? act.ar : act.en}</span>
                </span>
                <BidiValue mono className="text-[11px] opacity-75">
                  {act.time}
                </BidiValue>
              </div>
            ))}
          </CardContent>
        </Card>

        <Card className="lg:col-span-5">
          <CardHeader>
            <div>
              <CardTitle>{isAr ? 'جاهزية البيانات (جميع المصانع)' : 'Dataset Readiness (All Factories)'}</CardTitle>
              <CardDescription>
                {isAr ? '9 جاهز مقابل 3 بانتظار التحقق العلمي.' : '9 ready vs. 3 pending scientific readiness review.'}
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            <div
              className="flex h-7 w-full overflow-hidden rounded-full border text-[11px] font-semibold"
              style={{ borderColor: 'var(--border)', backgroundColor: 'var(--surface-elevated)' }}
            >
              <div
                className="flex items-center justify-center px-3"
                style={{ width: '75%', backgroundColor: 'var(--status-success-bg)', color: 'var(--status-success)' }}
              >
                {isAr ? 'جاهز: 9' : 'Ready: 9'}
              </div>
              <div
                className="flex items-center justify-center px-2 flex-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                {isAr ? 'معلق: 3' : 'Pending: 3'}
              </div>
            </div>
            <p className="text-[11px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'رفع ملف CSV وحده لا يحقق الجاهزية العلمية؛ يلزم اعتماد ربط الأعمدة والوحدات والتحقق من الجودة.'
                : 'Uploading a dataset alone never establishes readiness; schema mapping, physical unit normalization, and quality checks are mandatory.'}
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Factory Details Native <dialog> */}
      <Dialog
        open={inspectFactory !== null}
        onOpenChange={(open) => {
          if (!open) setInspectFactory(null);
        }}
        title={inspectFactory ? (isAr ? inspectFactory.nameAr : inspectFactory.nameEn) : ''}
        description={
          inspectFactory
            ? `${t(`sectors.${inspectFactory.sector}`)} · ${isAr ? inspectFactory.processLabelAr : inspectFactory.processLabelEn}`
            : ''
        }
      >
        {inspectFactory && (
          <div className="space-y-4 text-xs">
            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-[var(--radius-btn)] border p-3" style={{ borderColor: 'var(--border)' }}>
                <div style={{ color: 'var(--text-secondary)' }}>Factory ID (Demo UUID)</div>
                <div className="mt-1 font-medium"><BidiValue mono>{inspectFactory.factoryId}</BidiValue></div>
              </div>
              <div className="rounded-[var(--radius-btn)] border p-3" style={{ borderColor: 'var(--border)' }}>
                <div style={{ color: 'var(--text-secondary)' }}>{isAr ? 'الإنتاج والهدر' : 'Output & Pred. Waste'}</div>
                <div className="mt-1 font-medium">
                  <BidiValue>{inspectFactory.outputTonnes} t</BidiValue> · <BidiValue>{inspectFactory.predictedWasteKg} kg</BidiValue>
                </div>
              </div>
            </div>
            <Button variant="primary" size="md" onClick={() => handleOpenWorkspace(inspectFactory)}>
              <span>{isAr ? 'تبديل السياق وفتح النظرة العامة' : 'Switch context & open Executive Overview'}</span>
              <ArrowRight className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
            </Button>
          </div>
        )}
      </Dialog>
    </div>
  );
}
