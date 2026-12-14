import {
  ArrowLeft,
  ArrowRight,
  Flame,
  Languages,
  Layers,
  Milk,
  Moon,
  SkipForward,
  Sparkles,
  Sun,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { getSectorById, SECTOR_CATALOG } from '@/adapters/demo/workspaceFixtures';
import { useDemoContext } from '@/app/providers/DemoContextProvider';
import { useLocale } from '@/app/providers/I18nProvider';
import { useMotion } from '@/app/providers/MotionProvider';
import { useTheme } from '@/app/providers/ThemeProvider';
import { Button } from '@/components/ui/FormControls';
import { CinematicVideoPlayer } from '@/components/ui/CinematicVideoPlayer';
import { TaqaMindLogo } from '@/components/ui/TaqaMindLogo';
import type { SectorId } from '@/contracts/viewModels';

function IntroSectorIcon({ id }: { readonly id: SectorId }) {
  switch (id) {
    case 'iron':
      return <Flame className="h-5 w-5 text-[#f18a95]" aria-hidden="true" />;
    case 'food_beverage':
      return <Milk className="h-5 w-5 text-[#f18a95]" aria-hidden="true" />;
    case 'textile':
      return <Layers className="h-5 w-5 text-[#f18a95]" aria-hidden="true" />;
  }
}

export function SectorIntroPage() {
  const { t } = useTranslation();
  const { locale, toggleLocale } = useLocale();
  const { resolvedTheme, toggleTheme } = useTheme();
  const { reducedMotion, toggleReducedMotion } = useMotion();
  const { setActiveFactoryId } = useDemoContext();
  const navigate = useNavigate();
  const { sector: sectorParam } = useParams();

  const isAr = locale === 'ar';
  const sector = getSectorById(sectorParam);

  const handleEnterWorkspace = () => {
    setActiveFactoryId(sector.defaultFactoryId);
    void navigate('/workspace/overview');
  };

  return (
    <div className="flex min-h-dvh flex-col bg-[#0e1012]">
      {/* Focused Sector Intro Liquid Glass Top Bar matching 04-domain-intro-textile.jpg */}
      <header
        className="tm-glass-bar sticky top-0 z-30 flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 sm:px-6"
        style={{
          minHeight: 'var(--topbar-height)',
        }}
      >
        <div className="flex items-center gap-3 min-w-0">
          <Link to="/" className="shrink-0">
            <TaqaMindLogo showSubtitle />
          </Link>

          <Link
            to="/gateway"
            className="inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors hover:bg-[var(--surface-elevated)]"
            style={{
              borderColor: 'var(--border-strong)',
              color: 'var(--text-primary)',
            }}
          >
            <ArrowLeft className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
            <span>{t('nav.backToIndustries')}</span>
          </Link>
        </div>

        {/* Sector Video Switcher */}
        <nav aria-label={t('nav.industries')} className="hidden md:flex items-center gap-1.5">
          {SECTOR_CATALOG.map((item) => {
            const active = item.id === sector.id;
            return (
              <Link
                key={item.id}
                to={`/intro/${item.id}`}
                data-testid={`intro-switch-${item.id}`}
                className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'bg-[var(--brand-action)] text-white border-[var(--brand-border)]'
                    : 'text-[var(--text-secondary)] border-[var(--border)] hover:text-[var(--text-primary)]'
                }`}
              >
                {isAr ? item.titleAr : item.titleEn}
              </Link>
            );
          })}
        </nav>

        <div className="flex items-center gap-2 shrink-0">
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
            onClick={toggleReducedMotion}
            aria-label={t('common.motion.toggle')}
            aria-pressed={reducedMotion}
            title={reducedMotion ? t('common.motion.reduced') : t('common.motion.full')}
            data-testid="intro-motion-toggle"
          >
            <Sparkles
              className="h-4 w-4"
              style={{ color: reducedMotion ? 'var(--text-secondary)' : 'var(--brand-text)' }}
              aria-hidden="true"
            />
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
        </div>
      </header>

      {/* Full-Viewport Clean Cinematic Sector Video Stage — Zero Persistent Control Bar */}
      <CinematicVideoPlayer
        src={sector.videoSrc}
        backgroundSrc={sector.silentVideoSrc}
        poster={sector.poster}
        title={isAr ? sector.titleAr : sector.titleEn}
        testId={`sector-video-${sector.id}`}
        className="flex-1 min-h-[calc(100dvh-64px)]"
      >
        <div className="mx-auto flex h-full w-full max-w-[1440px] flex-col justify-center px-4 py-14 sm:px-6 lg:py-20">
          <div className="max-w-2xl space-y-5 tm-enter">
            <div className="flex items-center gap-3">
              <IntroSectorIcon id={sector.id} />
              <span className="text-xs font-semibold uppercase tracking-[0.2em] text-[#f38b98]">
                {isAr ? sector.eyebrowAr : sector.eyebrowEn}
              </span>
              <span className="tm-crimson-rule" aria-hidden="true" />
            </div>

            <h1 className="text-4xl sm:text-5xl lg:text-[4rem] font-bold tracking-[-0.035em] leading-[1.04] text-white drop-shadow-[0_4px_24px_rgba(0,0,0,0.48)]">
              {isAr ? sector.heroHeadlineAr : sector.heroHeadlineEn}
              <span className="block text-[#f38b98]">
                {isAr ? sector.heroHighlightAr : sector.heroHighlightEn}
              </span>
            </h1>

            <p className="max-w-xl text-base sm:text-lg leading-relaxed text-[#e5e9f0] drop-shadow-[0_2px_12px_rgba(0,0,0,0.55)]">
              {isAr ? sector.descriptionAr : sector.descriptionEn}
            </p>

            {/* Supported Sector Scientific Tasks */}
            <div className="flex flex-wrap gap-2">
              {(isAr ? sector.tasksAr : sector.tasksEn).map((task) => (
                <span
                  key={task}
                  className="rounded-full border border-white/25 bg-black/50 px-3 py-1 text-xs text-white/95 backdrop-blur-md"
                >
                  {task}
                </span>
              ))}
            </div>

            <div className="tm-crimson-rule" aria-hidden="true" />

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <button
                type="button"
                onClick={handleEnterWorkspace}
                data-testid="intro-enter-workspace"
                className="tm-btn-crimson inline-flex h-12 items-center gap-2 rounded-[var(--radius-btn)] px-7 text-sm font-semibold cursor-pointer"
              >
                <span>{t('nav.enterWorkspace')}</span>
                <ArrowRight className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
              </button>

              <button
                type="button"
                onClick={handleEnterWorkspace}
                data-testid={`sector-video-${sector.id}-skip`}
                className="tm-btn-glass inline-flex h-12 items-center gap-2 rounded-[var(--radius-btn)] px-5 text-sm font-medium cursor-pointer"
              >
                <SkipForward className="h-4 w-4" aria-hidden="true" />
                <span>{t('nav.skipIntro')}</span>
              </button>

              {/* Mobile sector switcher */}
              <div className="flex flex-wrap gap-1.5 md:hidden">
                {SECTOR_CATALOG.filter((s) => s.id !== sector.id).map((other) => (
                  <Link
                    key={other.id}
                    to={`/intro/${other.id}`}
                    className="tm-btn-glass inline-flex h-10 items-center rounded-[var(--radius-btn)] px-3 text-xs"
                  >
                    {isAr ? other.titleAr : other.titleEn}
                  </Link>
                ))}
              </div>
            </div>
          </div>
        </div>
      </CinematicVideoPlayer>
    </div>
  );
}
