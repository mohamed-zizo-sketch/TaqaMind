import { FactoryGuide } from './FactoryGuide';
import {
  Activity,
  BarChart3,
  BrainCircuit,
  Building2,
  Database,
  Factory,
  FileBarChart2,
  GitBranch,
  Languages,
  LayoutDashboard,
  LogIn,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Scale,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Sun,
} from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { useMotion } from '@/app/providers/MotionProvider';
import { useTheme } from '@/app/providers/ThemeProvider';
import { Button } from '@/components/ui/FormControls';
import { Dialog } from '@/components/ui/Dialog';
import { Select } from '@/components/ui/Select';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { TaqaMindLogo } from '@/components/ui/TaqaMindLogo';
import {
  PUBLIC_NAV_ROUTES,
  WORKSPACE_NAV_ROUTES,
} from '@/features/routes/routeInventory';

const NAV_ICONS: Record<string, ReactNode> = {
  '05': <LayoutDashboard className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '06': <Factory className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '07': <Database className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '08': <BrainCircuit className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '09': <BarChart3 className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '10': <GitBranch className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '11': <Scale className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '12': <Activity className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '13': <FileBarChart2 className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '14': <ShieldCheck className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
  '15': <Settings className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />,
};

import { BakerySession } from '@/features/ml/BakerySession';
import { BakeryPages } from '@/features/ml/BakeryPages';

export function WorkspaceShell() {
  const { t } = useTranslation();
  const { locale, toggleLocale } = useLocale();
  const { resolvedTheme, toggleTheme } = useTheme();
  const { reducedMotion, toggleReducedMotion } = useMotion();
  const { activeOrganization, activeFactory, factories, setActiveFactoryId } = useDemoContext();
  const {
    runtimeMode,
    setRuntimeMode,
    session,
    sessionChecked,
    logoutLive,
    organizations: liveOrgs,
    activeOrgId,
    setActiveOrgId,
    factories: liveFactories,
    activeFactoryId: liveFactoryId,
    setActiveFactoryId: setLiveFactoryId,
    trackedJobs,
  } = useLiveApi();
  const location = useLocation();
  const navigate = useNavigate();

  const isLive = runtimeMode === 'live';
  const simple = isLive && import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science';
  const [expanded,setExpanded]=useState(false);
  const labels:Record<string,[string,string]>={
    overview:['الرئيسية','Home'], factories:['اختيار المصنع','Choose factory'],
    datasets:['بيانات التدريب','Training data'], ml:['توقع الفاقد','Waste forecast'],
    jobs:['متابعة المهام','Track activity'], settings:['الإعدادات','Settings'],
    analytics:['تحليل التكاليف','Business Analytics'], optimization:['تخطيط الإنتاج','Production planning'],
    decisions:['دعم القرار','Decision Support'], reports:['التقارير','Reports'],admin:['إدارة الحسابات','Account access']
  };
  const label=(r:typeof WORKSPACE_NAV_ROUTES[number])=>simple?
    labels[r.samplePath.split('/').pop()??'']?.[isAr?0:1]??t(r.navKey):t(r.navKey);
  const unavailable:Record<string,[string,string]>={
    '/workspace/admin':['مسؤول المؤسسة هو اللي بيحدد صلاحيات حسابك. إدارة الحسابات مش متاحة هنا.','Ask your administrator for access changes. Account management is unavailable here.'],
  };
  const unavailableReason=simple?unavailable[location.pathname.replace(/\/$/,'')]:undefined;
  const basic=['overview','factories','datasets','ml','analytics','optimization','decisions','reports','jobs','settings'];
  const page=location.pathname.split('/').filter(Boolean).at(-1)??'';
  const special=simple&&['analytics','optimization','decisions','reports'].includes(page);
  const routes=simple? [...WORKSPACE_NAV_ROUTES].sort((a,b)=>{
    const rank=(path:string)=>{const i=basic.indexOf(path.split('/').pop()??'');return i<0?99:i};
    return rank(a.samplePath)-rank(b.samplePath)
  }):WORKSPACE_NAV_ROUTES;
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [quickQuery, setQuickQuery] = useState('');

  const handleQuickJump = (query: string) => {
    setQuickQuery(query);
    const trimmed = query.trim().toLowerCase();
    if (!trimmed) return;
    const match = WORKSPACE_NAV_ROUTES.find(
      (r) =>
        label(r).toLowerCase().includes(trimmed) || r.titleEn.toLowerCase().includes(trimmed) ||
        r.titleAr.includes(trimmed) ||
        r.samplePath.toLowerCase().includes(trimmed),
    );
    if (match && trimmed.length >= 1) {
      void navigate(match.samplePath);
    }
  };

  const handleLogout = async () => {
    await logoutLive();
    void navigate('/login');
  };

  const isAr = locale === 'ar';
  const liveActiveOrg = liveOrgs.find((o) => o.organization_id === activeOrgId) ?? liveOrgs[0];
  const orgName = isLive
    ? liveActiveOrg?.name ?? (activeOrgId || (isAr ? 'غير مصادق عليه' : 'Sign in required'))
    : isAr
      ? activeOrganization.nameAr
      : activeOrganization.nameEn;
  const userInitials = isLive && session?.display_name
    ? session.display_name
        .split(/\s+/)
        .slice(0, 2)
        .map((w) => w[0]?.toUpperCase() ?? '')
        .join('') || 'TM'
    : 'TM';
  const currentRoute = WORKSPACE_NAV_ROUTES.find((r) => location.pathname === r.path);
  const currentTitle = simple && currentRoute ? label(currentRoute) : currentRoute
    ? isAr
      ? currentRoute.titleAr
      : currentRoute.titleEn
    : t('overview.title');

  const renderNavLinks = (collapsed: boolean, onNavigate?: () => void) => (
    <div className="flex flex-1 flex-col justify-between gap-6 py-3">
      <nav aria-label={t('nav.workspaceLabel')} className="space-y-1 px-2.5">
        {routes.filter(r=>!simple||collapsed||expanded||r===currentRoute||basic.includes(r.samplePath.split('/').pop()??'')).map((route) => (
          <NavLink
            key={route.groupId}
            to={route.samplePath}
            onClick={onNavigate}
            aria-label={label(route)} title={collapsed ? label(route) : undefined}
            className={({ isActive }) =>
              `flex items-center justify-between gap-2 rounded-[var(--radius-btn)] px-3 py-2.5 text-[13px] font-medium transition-all ${
                collapsed ? 'justify-center px-2' : ''
              } ${
                isActive
                  ? 'tm-nav-active'
                  : 'text-[var(--text-secondary)] hover:bg-[var(--surface-elevated)] hover:text-[var(--text-primary)]'
              }`
            }
          >
            <span className="flex items-center gap-3 min-w-0">
              {NAV_ICONS[route.groupId]}
              {!collapsed && <span className="truncate">{label(route)}</span>}
            </span>
            {!collapsed && route.groupId === '12' && (
              <span
                className="rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
                style={{
                  backgroundColor: 'var(--brand-tint)',
                  color: 'var(--brand-text)',
                  border: '1px solid var(--brand-border)',
                }}
              >
                {isLive ? trackedJobs.length : 6}
              </span>
            )}
          </NavLink>
        ))}
        {simple&&!collapsed&&<button type="button" aria-expanded={expanded} className="w-full text-start px-3 py-3 text-sm underline underline-offset-4" onClick={()=>setExpanded(!expanded)}>
          {expanded?(isAr?'إخفاء الأدوات الإضافية':'Show fewer tools'):(isAr?'أدوات إضافية':'More tools')}
        </button>}
      </nav>

      {!collapsed && !simple && (
        <div className="space-y-3 px-4 pt-3 border-t" style={{ borderColor: 'var(--border)' }}>
          <div>
            <p
              className="text-[11px] font-semibold uppercase tracking-[0.06em]"
              style={{ color: 'var(--text-secondary)' }}
            >
              {t('nav.publicLabel')}
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {PUBLIC_NAV_ROUTES.map((route) => (
                <Link
                  key={route.groupId}
                  to={route.samplePath}
                  onClick={onNavigate}
                  className="rounded-[var(--radius-sm)] border px-2 py-1 text-[11px] transition-colors hover:bg-[var(--surface-elevated)]"
                  style={{
                    borderColor: 'var(--border)',
                    color: 'var(--text-secondary)',
                  }}
                >
                  {t(route.navKey)}
                </Link>
              ))}
            </div>
          </div>

          <p
            className="border-s-2 ps-3 text-[11px] leading-relaxed"
            style={{ color: 'var(--text-secondary)', borderColor: 'var(--brand)' }}
          >
            {t('nav.sidebarTagline')}
          </p>
        </div>
      )}
    </div>
  );

  return (
    <div data-simple={simple} className="min-h-dvh flex flex-col" style={{ backgroundColor: 'var(--bg)' }}>
      <a href="#main-content" className="skip-link">
        {t('common.skipToContent')}
      </a>

      {/* Persistent 64px Liquid Glass top bar matching 05-executive-overview.jpg */}
      <header
        className="tm-glass-bar sticky top-0 z-30 flex items-center justify-between gap-2 border-b px-3 sm:px-5"
        style={{
          height: 'var(--topbar-height)',
        }}
      >
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="lg:hidden shrink-0">
            <Button
              variant="ghost"
              size="icon"
              aria-label={t('common.openMenu')}
              aria-expanded={mobileMenuOpen}
              onClick={() => setMobileMenuOpen(true)}
              data-testid="mobile-menu-button"
            >
              <Menu className="h-5 w-5" aria-hidden="true" />
            </Button>
          </span>

          <Link to="/" className="shrink-0" title={t('nav.landing')}>
            <TaqaMindLogo showSubtitle />
          </Link>

          <div
            className="tm-glass-pill hidden md:flex items-center gap-2 px-3 py-1.5 text-xs min-w-0"
            style={{
              color: 'var(--text-primary)',
            }}
          >
            <Building2 className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
            {isLive && liveOrgs.length > 1 ? (
              <select
                aria-label={isAr ? 'اختر المؤسسة' : 'Select organization'}
                value={activeOrgId}
                onChange={(e) => setActiveOrgId(e.target.value)}
                data-testid="live-org-select"
                className="bg-transparent text-xs font-medium outline-none cursor-pointer max-w-[180px]"
                style={{ color: 'var(--text-primary)' }}
              >
                {liveOrgs.map((o) => (
                  <option key={o.organization_id} value={o.organization_id} style={{ backgroundColor: '#12141c', color: '#fff' }}>
                    {o.name}
                  </option>
                ))}
              </select>
            ) : (
              <span className="truncate max-w-[180px] font-medium" data-testid="active-org-name">
                {orgName}
              </span>
            )}
          </div>

          <span className="hidden sm:inline-flex">
            {isLive ? (
              <StatusBadge
                tone={session ? 'info' : 'warning'}
                label={
                  session
                    ? isAr
                      ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'مساحة المخبز' : 'اتصال حي · أكاديمي')
                      : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Bakery workspace' : 'Live API · Synthetic')
                    : isAr
                      ? 'اتصال حي · يتطلب الدخول'
                      : 'Live API · Sign In'
                }
              />
            ) : (
              <StatusBadge tone="brand" label={t('common.demoData')} />
            )}
          </span>
        </div>

        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          {/* Liquid Glass Search Input matching 05-executive-overview.jpg */}
          <div className="tm-glass-pill relative hidden xl:flex items-center gap-2 px-3 h-9 w-[230px]">
            <Search className="h-3.5 w-3.5 shrink-0" style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
            <input
              type="search"
              value={quickQuery}
              onChange={(e) => setQuickQuery(e.target.value)}
              onKeyDown={e=>{if(e.key==='Enter')handleQuickJump(quickQuery)}}
              placeholder={isAr ? 'ابحث في طاقة مايند...' : 'Search TaqaMind...'}
              aria-label={isAr ? 'بحث سريع في مساحات العمل' : 'Quick workspace search'}
              className="w-full bg-transparent text-xs outline-none placeholder:text-[var(--text-secondary)]"
              style={{ color: 'var(--text-primary)' }}
            />
            <kbd
              className="shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px]"
              style={{ borderColor: 'var(--border)', color: 'var(--text-secondary)' }}
            >
              Enter
            </kbd>
          </div>

          <Button
            variant="secondary"
            size="sm"
            onClick={toggleLocale}
            title={
              locale === 'en' ? t('common.language.switchToAr') : t('common.language.switchToEn')
            }
            data-testid="lang-toggle"
          >
            <Languages className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{locale === 'en' ? t('common.language.ar') : t('common.language.en')}</span>
            <span className="sr-only">
              {' '}
              — {locale === 'en' ? t('common.language.switchToAr') : t('common.language.switchToEn')}
            </span>
          </Button>

          <Button
            variant="secondary"
            size="icon"
            onClick={toggleTheme}
            aria-label={t('common.theme.toggle')}
            data-testid="theme-toggle"
          >
            {resolvedTheme === 'dark' ? (
              <Sun className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Moon className="h-4 w-4" aria-hidden="true" />
            )}
          </Button>

          <span className="hidden md:inline-flex">
            <Button
              variant="secondary"
              size="icon"
              onClick={toggleReducedMotion}
              aria-label={t('common.motion.toggle')}
              aria-pressed={reducedMotion}
              title={reducedMotion ? t('common.motion.reduced') : t('common.motion.full')}
              data-testid="motion-toggle"
            >
              <Sparkles
                className="h-4 w-4"
                style={{ color: reducedMotion ? 'var(--text-secondary)' : 'var(--brand-text)' }}
                aria-hidden="true"
              />
            </Button>
          </span>

          {isLive ? (
            session ? (
              <div className="hidden lg:inline-flex items-center gap-1.5">
                <Link
                  to="/login"
                  data-testid="live-user-badge"
                  className="tm-glass-pill inline-flex items-center gap-2 px-2.5 py-1 text-xs hover:border-[var(--brand-border)]"
                  style={{ color: 'var(--text-primary)' }}
                  title={`${session.display_name} (${session.user_id})`}
                >
                  <span
                    className="flex h-6 w-6 items-center justify-center rounded-full text-[10px] font-bold text-white"
                    style={{ background: 'var(--brand-gradient)' }}
                    aria-hidden="true"
                  >
                    {userInitials}
                  </span>
                  <span className="hidden 2xl:inline font-medium max-w-[130px] truncate">
                    {session.display_name}
                  </span>
                </Link>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void handleLogout()}
                  data-testid="live-logout-button"
                  title={isAr ? 'تسجيل الخروج' : 'Sign out'}
                >
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden xl:inline">{isAr ? 'خروج' : 'Sign Out'}</span>
                </Button>
              </div>
            ) : (
              <Link
                to={`/login?next=${encodeURIComponent(location.pathname)}`}
                data-testid="live-signin-link"
                className="tm-btn-crimson inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-btn)] px-3 text-xs font-semibold"
              >
                <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{isAr ? 'تسجيل الدخول' : 'Sign In'}</span>
              </Link>
            )
          ) : (
            <Link
              to="/login"
              className="tm-glass-pill hidden lg:inline-flex items-center gap-2 px-2.5 py-1 text-xs hover:border-[var(--brand-border)]"
              style={{
                color: 'var(--text-primary)',
              }}
              title={t('common.demoAuthNotice')}
            >
              <span
                className="flex h-6 w-6 items-center justify-center rounded-full text-[10px] font-bold text-white"
                style={{ background: 'var(--brand-gradient)' }}
                aria-hidden="true"
              >
                TM
              </span>
              <span className="hidden 2xl:inline font-medium">{t('common.demoUser')}</span>
            </Link>
          )}
        </div>
      </header>

      <div className="flex flex-1 min-h-0">
        {/* Desktop & Tablet Collapsible Liquid Glass Sidebar */}
        <aside
          data-testid="workspace-sidebar"
          data-collapsed={sidebarCollapsed ? 'true' : 'false'}
          className="tm-glass-sidebar hidden lg:flex shrink-0 flex-col border-e transition-[width] duration-200"
          style={{
            width: sidebarCollapsed ? 'var(--sidebar-collapsed)' : 'var(--sidebar-width)',
          }}
        >
          <div
            className={`flex items-center border-b px-3 py-2.5 ${
              sidebarCollapsed ? 'justify-center' : 'justify-between'
            }`}
            style={{ borderColor: 'var(--border)' }}
          >
            {!sidebarCollapsed && (
              <span
                className="text-[11px] font-semibold uppercase tracking-[0.08em]"
                style={{ color: 'var(--text-secondary)' }}
              >
                {t('nav.workspaceLabel')}
              </span>
            )}
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setSidebarCollapsed((prev) => !prev)}
              aria-label={sidebarCollapsed ? t('common.expandSidebar') : t('common.collapseSidebar')}
              aria-expanded={!sidebarCollapsed}
              data-testid="sidebar-collapse-toggle"
            >
              {sidebarCollapsed ? (
                <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
              ) : (
                <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
              )}
            </Button>
          </div>

          {renderNavLinks(sidebarCollapsed)}
        </aside>

        {/* Mobile Native <dialog> Navigation Drawer */}
        <Dialog
          open={mobileMenuOpen}
          onOpenChange={setMobileMenuOpen}
          title={t('nav.workspaceLabel')}
          description={orgName}
          drawer
        >
          <div className="-mx-5 -my-4 flex min-h-full flex-col">
            {renderNavLinks(false, () => setMobileMenuOpen(false))}
          </div>
        </Dialog>

        {/* Main Workspace Canvas */}
        <main
          id="main-content"
          className="flex-1 min-w-0 px-4 py-5 sm:px-6 lg:px-7"
        >
          <div className="mx-auto max-w-[1360px] space-y-5">
            <BakerySession key={[runtimeMode,session?.user_id,session?.expires_at,activeOrgId,liveFactoryId].join('/')}>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <nav aria-label="Breadcrumb" className="flex items-center gap-1.5" style={{ color: 'var(--text-secondary)' }}>
                <Link to="/workspace/overview" className="hover:underline">
                  {t('overview.breadcrumb')}
                </Link>
                <span aria-hidden="true">/</span>
                <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                  {currentTitle}
                </span>
              </nav>
              {simple && session && liveFactories.some(f=>f.factory_id===liveFactoryId) && basic.includes(page) && <FactoryGuide ar={isAr} page={page} title={currentTitle}/>}

              <div className="flex flex-wrap items-center gap-2">
                {isLive ? (
                  liveFactories.length > 0 ? (
                    <Select
                      value={liveFactoryId}
                      onValueChange={setLiveFactoryId}
                      ariaLabel={isAr ? 'تبديل المصنع المصرح به' : 'Switch authorized live factory'}
                      options={liveFactories.map((f) => ({
                        value: f.factory_id,
                        label: liveFactories.filter(x=>x.name===f.name).length===1?f.name:f.name+' · '+f.factory_id.slice(0,8),
                      }))}
                    />
                  ) : (
                    <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                      {session
                        ? isAr
                          ? 'لا توجد مصانع مصرح بها'
                          : 'No authorized factories'
                        : isAr
                          ? 'يرجى تسجيل الدخول لتحميل المصانع'
                          : 'Sign in to load authorized factories'}
                    </span>
                  )
                ) : (
                  <Select
                    value={activeFactory.factoryId}
                    onValueChange={setActiveFactoryId}
                    ariaLabel={isAr ? 'تبديل المصنع النشط' : 'Switch active demo factory'}
                    options={factories.map((f) => ({
                      value: f.factoryId,
                      label: isAr ? f.nameAr : f.nameEn,
                    }))}
                  />
                )}
                <span className="sm:hidden">
                  <StatusBadge
                    tone={isLive ? 'info' : 'brand'}
                    label={isLive ? (isAr ? 'اتصال حي' : 'Live API') : t('common.demoData')}
                  />
                </span>
              </div>
            </div>

            {isLive && sessionChecked && !session && (
              <div
                role="alert"
                data-testid="live-auth-required-banner"
                className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border px-4 py-3 text-xs"
                style={{
                  backgroundColor: 'var(--status-warning-bg)',
                  borderColor: 'var(--status-warning-border)',
                  color: 'var(--text-primary)',
                }}
              >
                <div className="flex items-center gap-2.5">
                  <ShieldAlert className="h-4 w-4 shrink-0" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />
                  <span>
                    {isAr
                      ? 'الوضع الحي نشط. سجّل الدخول بحساب مصرح به للتعامل مع الخادم الخلفي (/api/v1) دون عرض بيانات وهمية.'
                      : 'Live Backend mode is active. Sign in with an authorized account to access /api/v1 — demo fixtures are never substituted for live data.'}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <Link
                    to={`/login?next=${encodeURIComponent(location.pathname)}`}
                    className="tm-btn-crimson inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-btn)] px-3 text-xs font-semibold"
                  >
                    <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{isAr ? 'تسجيل الدخول الحي' : 'Sign In (Live)'}</span>
                  </Link>
                  <Button variant="secondary" size="sm" onClick={() => setRuntimeMode('demo')}>
                    {isAr ? 'وضع المعاينة المعزول' : 'Isolated Demo'}
                  </Button>
                </div>
              </div>
            )}

            
            {special?<BakeryPages key={page} ar={isAr} page={page} title={currentTitle}/>:unavailableReason?<section className="tm-glass-panel p-6 space-y-4">
              <h1 className="text-2xl font-bold">{currentTitle}</h1>
              <p>{unavailableReason[isAr?0:1]}</p>
              <Link className="inline-block underline underline-offset-4" to="/workspace/ml">{isAr?'فتح توقع الفاقد':'Open waste forecast'}</Link>
            </section>:<Outlet />}
            </BakerySession>
          </div>
        </main>
      </div>
    </div>
  );
}

