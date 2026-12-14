import {
  ArrowRight,
  Building2,
  Flame,
  Languages,
  Layers,
  Milk,
  Moon,
  Play,
  SkipForward,
  Sun,
  UserCheck,
} from 'lucide-react';
import { useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';
import { SECTOR_CATALOG } from '@/adapters/demo/workspaceFixtures';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { useMotion } from '@/app/providers/MotionProvider';
import { useTheme } from '@/app/providers/ThemeProvider';
import { Button } from '@/components/ui/Button';
import { HoverVideoPreview } from '@/components/ui/HoverVideoPreview';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { TaqaMindLogo } from '@/components/ui/TaqaMindLogo';
import type { SectorId } from '@/contracts/viewModels';

function GatewayIcon({ id }: { readonly id: SectorId }) {
  switch (id) {
    case 'iron':
      return <Flame className="h-5 w-5 text-[#f18a95]" aria-hidden="true" />;
    case 'food_beverage':
      return <Milk className="h-5 w-5 text-[#f18a95]" aria-hidden="true" />;
    case 'textile':
      return <Layers className="h-5 w-5 text-[#f18a95]" aria-hidden="true" />;
  }
}

export function IndustryGatewayPage() {
  const { t } = useTranslation();
  const { locale, toggleLocale } = useLocale();
  const { resolvedTheme, toggleTheme } = useTheme();
  const { reducedMotion } = useMotion();
  const { activeOrganization, setActiveFactoryId, factories } = useDemoContext();
  const { runtimeMode, session, organizations: liveOrgs, activeOrgId } = useLiveApi();
  const navigate = useNavigate();

  const isAr = locale === 'ar';
  const isLive = runtimeMode === 'live';
  const [selectedSector, setSelectedSector] = useState<SectorId>('textile');
  const liveOrg = liveOrgs.find((o) => o.organization_id === activeOrgId) ?? liveOrgs[0];
  const orgName = isLive
    ? liveOrg?.name ?? (activeOrgId || (isAr ? 'الاتصال الحي' : 'Live Backend'))
    : isAr
      ? activeOrganization.nameAr
      : activeOrganization.nameEn;

  const enterSectorIntro = (sectorId: SectorId, defaultFactoryId: string) => {
    setActiveFactoryId(defaultFactoryId);
    void navigate(`/intro/${sectorId}`);
  };

  const enterWorkspaceDirect = (defaultFactoryId: string) => {
    setActiveFactoryId(defaultFactoryId);
    void navigate('/workspace/overview');
  };

  const handleCardKeyDown = (e: KeyboardEvent<HTMLButtonElement>, idx: number) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      const delta = e.key === 'ArrowRight' ? 1 : -1;
      const nextIdx = (idx + delta + SECTOR_CATALOG.length) % SECTOR_CATALOG.length;
      setSelectedSector(SECTOR_CATALOG[nextIdx]!.id);
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      const s = SECTOR_CATALOG[idx]!;
      enterSectorIntro(s.id, s.defaultFactoryId);
    }
  };

  return (
    <div className="flex min-h-dvh flex-col" style={{ backgroundColor: 'var(--bg)' }}>
      {/* Gateway Top Bar — Liquid Glass matching 03-industry-gateway.jpg */}
      <header
        className="tm-glass-bar sticky top-0 z-30 flex items-center justify-between gap-2 border-b px-4 sm:px-6"
        style={{
          height: 'var(--topbar-height)',
        }}
      >
        <div className="flex items-center gap-3 min-w-0">
          <Link to="/" className="shrink-0">
            <TaqaMindLogo showSubtitle />
          </Link>
          <div
            className="hidden md:flex items-center gap-2 rounded-[var(--radius-btn)] border px-3 py-1.5 text-xs"
            style={{
              backgroundColor: 'var(--surface-elevated)',
              borderColor: 'var(--border)',
              color: 'var(--text-primary)',
            }}
          >
            <Building2 className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
            <span className="truncate font-medium">{orgName}</span>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <span className="hidden sm:inline-flex">
            <StatusBadge
              tone={isLive ? 'info' : 'brand'}
              label={isLive ? (isAr ? (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'اتصال حي · مخبز محلي' : 'اتصال حي · أكاديمي') : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Live API · Local Bakery' : 'Live API · Synthetic')) : t('common.demoData')}
            />
          </span>

          <Button
            variant="secondary"
            size="sm"
            onClick={toggleLocale}
            title={isAr ? t('common.language.switchToEn') : t('common.language.switchToAr')}
            data-testid="lang-toggle"
          >
            <Languages className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{isAr ? t('common.language.en') : t('common.language.ar')}</span>
            <span className="sr-only">
              {' '}— {isAr ? t('common.language.switchToEn') : t('common.language.switchToAr')}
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

          <Link
            to="/login"
            className="hidden lg:inline-flex items-center gap-2 rounded-[var(--radius-pill)] border px-3 py-1.5 text-xs font-medium"
            style={{
              backgroundColor: 'var(--surface-elevated)',
              borderColor: 'var(--border)',
              color: 'var(--text-primary)',
            }}
          >
            <UserCheck className="h-3.5 w-3.5" style={{ color: 'var(--status-info)' }} aria-hidden="true" />
            <span>{isLive ? session?.display_name ?? (isAr ? 'تسجيل الدخول' : 'Sign In') : t('common.demoUser')}</span>
          </Link>
        </div>
      </header>

      {/* Main Gateway Stage */}
      <div className="mx-auto flex w-full max-w-[1440px] flex-1 flex-col justify-center gap-7 px-4 py-8 sm:px-6 lg:py-10">
        <div className="space-y-2.5 tm-enter">
          <div className="flex items-center gap-3">
            <span className="text-xs font-semibold uppercase tracking-[0.2em]" style={{ color: 'var(--brand-text)' }}>
              {isAr ? 'بوابة القطاعات الصناعية' : 'INDUSTRY GATEWAY'}
            </span>
            <span className="tm-crimson-rule" aria-hidden="true" />
          </div>
          <h1 className="text-3xl sm:text-4xl lg:text-[2.75rem] font-bold tracking-[-0.025em]" style={{ color: 'var(--text-primary)' }}>
            {isAr ? (
              <>
                اختر <span style={{ color: 'var(--brand-text)' }}>قطاعك الصناعي.</span>
              </>
            ) : (
              <>
                Choose your <span style={{ color: 'var(--brand-text)' }}>industry.</span>
              </>
            )}
          </h1>
          <p className="text-sm sm:text-base" style={{ color: 'var(--text-secondary)' }}>
            {isAr
              ? 'ذكاء صناعي متخصص لعملياتك مع معاينة سينمائية حقيقية لكل قطاع.'
              : 'Specialized intelligence for your industrial operations with live sector video previews.'}
          </p>
        </div>

        {/* Expandable 3-Sector Interactive Showcase */}
        <div
          aria-label={isAr ? 'اختر القطاع الصناعي' : 'Select industrial sector'}
          className="flex flex-col gap-4 lg:h-[440px] lg:flex-row"
        >
          {SECTOR_CATALOG.map((sector, idx) => {
            const isSelected = selectedSector === sector.id;
            const sectorFactories = factories.filter((f) => f.sector === sector.id);

            return (
              <article
                key={sector.id}
                onMouseEnter={() => setSelectedSector(sector.id)}
                data-testid={`gateway-card-${sector.id}`}
                className={`group relative flex min-h-[300px] flex-col justify-between overflow-hidden rounded-[var(--radius-card)] border p-5 transition-all duration-300 ${
                  isSelected ? 'lg:flex-[1.55]' : 'lg:flex-1'
                }`}
                  style={{
                    borderColor: isSelected ? '#fb7185' : 'var(--glass-border-strong)',
                    boxShadow: isSelected
                      ? '0 0 0 1px rgba(244,63,94,0.65), 0 22px 54px rgba(225,29,59,0.28), inset 0 1px 0 rgba(255,255,255,0.24)'
                      : '0 12px 32px rgba(0,0,0,0.42), inset 0 1px 0 rgba(255,255,255,0.12)',
                    backgroundColor: '#0c0e12',
                  }}
              >
                <img
                  src={sector.poster}
                  alt={isAr ? sector.titleAr : sector.titleEn}
                  className="absolute inset-0 h-full w-full object-cover object-center brightness-[1.10] contrast-[1.09] saturate-[1.14] transition-transform duration-500 group-hover:scale-105"
                />
                <HoverVideoPreview
                  src={sector.silentVideoSrc}
                  poster={sector.poster}
                  active={isSelected && !reducedMotion}
                  className="absolute inset-0 h-full w-full object-cover object-center brightness-[1.08] contrast-[1.08] saturate-[1.14]"
                />
                <div
                  aria-hidden="true"
                  className="absolute inset-0"
                  style={{
                    background: isSelected
                      ? 'linear-gradient(180deg, rgba(10,12,15,0.28) 0%, transparent 32%, rgba(10,12,15,0.62) 66%, rgba(10,12,15,0.95) 100%)'
                      : 'linear-gradient(180deg, rgba(10,12,15,0.34) 0%, transparent 36%, rgba(10,12,15,0.72) 68%, rgba(10,12,15,0.95) 100%)',
                  }}
                />

                {/* Top pill metadata */}
                <div className="relative z-10 flex items-center justify-between gap-2">
                  <span className="rounded-full border border-white/25 bg-black/55 px-3 py-1 text-[11px] font-medium text-white/90 backdrop-blur-sm">
                    {sectorFactories.length}{' '}
                    {isAr ? 'مصانع تجريبية' : sectorFactories.length === 1 ? 'Demo Plant' : 'Demo Plants'}
                  </span>
                  <button
                    type="button"
                    aria-pressed={isSelected}
                    onClick={() => setSelectedSector(sector.id)}
                    onKeyDown={(e) => handleCardKeyDown(e, idx)}
                    className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold cursor-pointer transition-colors ${
                      isSelected
                        ? 'border-[#f18a95]/60 bg-[#922c40] text-white'
                        : 'border-white/25 bg-black/55 text-white/85 hover:border-[#f18a95]'
                    }`}
                  >
                    {isSelected ? (isAr ? 'محدد' : 'Selected') : (isAr ? 'اختر القطاع' : 'Select')}
                  </button>
                </div>

                {/* Bottom info & interactive CTAs */}
                <div className="relative z-10 space-y-3">
                  <div className="flex items-center gap-2.5">
                    <GatewayIcon id={sector.id} />
                    <h2 className="text-xl sm:text-2xl font-bold text-white">
                      {isAr ? sector.titleAr : sector.titleEn}
                    </h2>
                  </div>

                  <p className="text-xs sm:text-sm leading-relaxed text-[#d1d5db]">
                    {isAr ? sector.taglineAr : sector.taglineEn}
                  </p>

                  {isSelected && (
                    <div className="space-y-3 pt-1">
                      <p className="text-xs leading-relaxed text-white/75">
                        {isAr ? sector.descriptionAr : sector.descriptionEn}
                      </p>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => enterSectorIntro(sector.id, sector.defaultFactoryId)}
                          data-testid={`gateway-enter-intro-${sector.id}`}
                          className="tm-btn-crimson inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-btn)] px-4 text-xs font-semibold cursor-pointer"
                        >
                          <Play className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{isAr ? 'مشاهدة المقدمة السينمائية' : 'Watch sector intro'}</span>
                        </button>

                        <button
                          type="button"
                          onClick={() => enterWorkspaceDirect(sector.defaultFactoryId)}
                          className="inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-btn)] border border-white/30 bg-black/50 px-3.5 text-xs font-medium text-white hover:bg-white/10 cursor-pointer"
                        >
                          <span>{t('nav.enterWorkspace')}</span>
                          <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>

        {/* Bottom Gateway Bar matching 03-industry-gateway.png */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-t pt-5" style={{ borderColor: 'var(--border)' }}>
          <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
            {isAr ? 'استكشف قطاعك الصناعي ثم انتقل إلى مساحة العمل التحليلية.' : 'Explore your sector. Enter your workspace.'}
          </p>

          <Link
            to="/workspace/overview"
            data-testid="gateway-skip-intro"
            className="inline-flex h-10 items-center gap-2 rounded-full border px-5 text-xs font-medium transition-colors hover:bg-[var(--surface-elevated)]"
            style={{
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          >
            <SkipForward className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{t('nav.skipIntro')}</span>
          </Link>
        </div>
      </div>
    </div>
  );
}
