import './landing.css';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import {
  ArrowRight,
  BarChart3,
  BrainCircuit,
  CheckCircle2,
  Factory,
  Flame,
  GitBranch,
  Languages,
  Layers,
  Milk,
  Moon,
  Play,
  Scale,
  ShieldCheck,
  Sparkles,
  Sun,
} from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { BRAND_MEDIA, SECTOR_CATALOG } from '@/adapters/demo/workspaceFixtures';
import { useLocale } from '@/app/providers/I18nProvider';
import { useMotion } from '@/app/providers/MotionProvider';
import { useTheme } from '@/app/providers/ThemeProvider';
import { Button } from '@/components/ui/Button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/Card';
import { CinematicVideoPlayer } from '@/components/ui/CinematicVideoPlayer';
import { HoverVideoPreview } from '@/components/ui/HoverVideoPreview';
import { Input } from '@/components/ui/Input';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { TaqaMindLogo } from '@/components/ui/TaqaMindLogo';
import type { SectorId } from '@/contracts/viewModels';

function SectorIcon({ id }: { readonly id: SectorId }) {
  switch (id) {
    case 'iron':
      return <Flame className="h-4 w-4 text-[#ff3b5c]" aria-hidden="true" />;
    case 'food_beverage':
      return <Milk className="h-4 w-4 text-[#ff3b5c]" aria-hidden="true" />;
    case 'textile':
      return <Layers className="h-4 w-4 text-[#ff3b5c]" aria-hidden="true" />;
  }
}

const SECTOR_IMG_POS: Record<SectorId, string> = {
  iron: 'object-[50%_50%]',
  food_beverage: 'object-[50%_42%]',
  textile: 'object-[50%_20%]',
};

export function LandingPage() {
  const { t } = useTranslation();
  const { locale, toggleLocale } = useLocale();
  const { resolvedTheme, toggleTheme } = useTheme();
  const { reducedMotion, toggleReducedMotion } = useMotion();

  const [hoveredSector, setHoveredSector] = useState<SectorId | null>(null);
  const [heroViewerOpen, setHeroViewerOpen] = useState(false);
  const [contactName, setContactName] = useState('');
  const [contactOrg, setContactOrg] = useState('');
  const [contactEmail, setContactEmail] = useState('');
  const [contactSector, setContactSector] = useState<SectorId>('textile');
  const [contactError, setContactError] = useState<string | null>(null);
  const [contactSubmitted, setContactSubmitted] = useState(false);

  const isAr = locale === 'ar';
  const { session, sessionChecked, runtimeMode } = useLiveApi();
  const account = runtimeMode === 'live' ? session : null;
  const entry = account ? '/workspace/factories' : '/login';
  const choose = isAr ? 'اختار المصنع' : 'Choose factory';
  const initials = account?.display_name.trim().split(/\s+/).slice(0, 2).map(part => part[0]).join('').toUpperCase();

  const handleDemoRequest = (e: FormEvent) => {
    e.preventDefault();
    if (!contactName.trim() || !contactOrg.trim() || !contactEmail.includes('@')) {
      setContactError(
        isAr
          ? 'يرجى إدخال الاسم، المؤسسة، وبريد إلكتروني صالح.'
          : 'Please enter your name, organization, and a valid work email address.',
      );
      setContactSubmitted(false);
      return;
    }
    setContactError(null);
    setContactSubmitted(true);
  };

  const capabilities = [
    {
      icon: <BrainCircuit className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
      code: 'ML',
      titleEn: 'Machine Learning',
      titleAr: 'محرك التعلم الآلي',
      descEn:
        'Scientific prediction models with hold-out evidence, drift flagging, and strict out-of-envelope abstention (SQL NULL, never zero).',
      descAr:
        'نماذج تنبؤ علمية بأدلة تحقق وتنبيهات انحراف وامتناع صارم خارج نطاق الموثوقية (قيمة فارغة NULL وليست صفرًا).',
      to: '/workspace/ml',
    },
    {
      icon: <BarChart3 className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
      code: 'BA',
      titleEn: 'Business Analytics',
      titleAr: 'التحليلات الاقتصادية',
      descEn:
        'Exact Decimal financial valuation built on approved unit-cost inputs, strictly separating indicative impact from realized savings.',
      descAr:
        'تقييم اقتصادي دقيق بقيم عشرية مبني على مدخلات تكلفة معتمدة مع فصل صارم بين الأثر الاسترشادي والوفورات الفعلية.',
      to: '/workspace/analytics',
    },
    {
      icon: <GitBranch className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
      code: 'OR',
      titleEn: 'Operations Research',
      titleAr: 'بحوث العمليات والجدولة',
      descEn:
        'Mathematical optimization for resource allocation and multi-stage machine scheduling with transparent solver feasibility states.',
      descAr:
        'تحسين رياضي لتوزيع الموارد وجدولة الماكينات متعددة المراحل مع إظهار شفاف لحالة الحل والقيود التشغيلية.',
      to: '/workspace/optimization',
    },
    {
      icon: <Scale className="h-5 w-5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />,
      code: 'CEI',
      titleEn: 'Cross-Engine Integration',
      titleAr: 'التكامل عبر المحركات (CEI)',
      descEn:
        'Unified ML -> BA -> OR decision synthesis with full dataset/model provenance and mandatory human operational review (zero auto-actuation).',
      descAr:
        'تجميع موحّد للقرار عبر المحركات الثلاثة بسلسلة مصدر كاملة ومراجعة بشرية إلزامية دون تشغيل صناعي آلي.',
      to: '/workspace/decisions',
    },
  ] as const;

  return (
    <div className="relative flex flex-1 flex-col bg-[#080a0e]">
      {/* Floating Inset Liquid Glass Navigation Bar — blurs live hero video right underneath it */}
      <div className="pointer-events-none fixed inset-x-0 top-3.5 z-40 px-4 sm:px-7 lg:px-10">
        <header
          className="tm-lp-nav pointer-events-auto relative mx-auto flex h-[60px] max-w-[1440px] items-center justify-between gap-3 rounded-[14px] px-4 sm:px-5"
        >
          <div className="flex items-center gap-4 shrink-0">
            <Link to="/" className="shrink-0">
              <TaqaMindLogo showSubtitle />
            </Link>
            <span className="hidden lg:block h-6 w-px bg-white/15" aria-hidden="true" />
          </div>

          <nav
            aria-label={t('nav.publicLabel')}
            className="hidden lg:flex items-center gap-7 text-[13.5px] font-medium tracking-[-0.01em]"
          >
            <a href="#platform" className="text-white/90 transition-colors hover:text-[#ff4d6d]">
              {t('nav.platform')}
            </a>
            <a href="#industries" className="text-white/90 transition-colors hover:text-[#ff4d6d]">
              {t('nav.industries')}
            </a>
            <a href="#about" className="text-white/90 transition-colors hover:text-[#ff4d6d]">
              {t('nav.about')}
            </a>
            <a href="#contact" className="text-white/90 transition-colors hover:text-[#ff4d6d]">
              {t('nav.contact')}
            </a>
          </nav>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={toggleLocale}
              title={isAr ? t('common.language.switchToEn') : t('common.language.switchToAr')}
              data-testid="lang-toggle"
              className="tm-lp-cta-glass inline-flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium cursor-pointer"
            >
              <Languages className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{isAr ? t('common.language.en') : t('common.language.ar')}</span>
              <span className="sr-only">
                {' '}— {isAr ? t('common.language.switchToEn') : t('common.language.switchToAr')}
              </span>
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={t('common.theme.toggle')}
              data-testid="theme-toggle"
              className="tm-lp-cta-glass inline-flex h-8 w-8 items-center justify-center rounded-full cursor-pointer"
            >
              {resolvedTheme === 'dark' ? (
                <Sun className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Moon className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>

            <button
              type="button"
              onClick={toggleReducedMotion}
              aria-label={t('common.motion.toggle')}
              aria-pressed={reducedMotion}
              title={reducedMotion ? t('common.motion.reduced') : t('common.motion.full')}
              className="hidden md:inline-flex h-8 w-8 items-center justify-center rounded-full text-[#ff4d6d] transition-colors hover:bg-white/10 cursor-pointer"
            >
              <Sparkles
                className="h-4 w-4"
                style={{ color: reducedMotion ? 'var(--text-secondary)' : '#ff4d6d' }}
                aria-hidden="true"
              />
            </button>

            <Link
              to={entry}
              data-testid={account ? 'landing-account' : 'landing-signin-link'}
              title={account?.display_name}
              className="tm-lp-cta-glass inline-flex gap-2 h-8 items-center justify-center rounded-[9px] px-3.5 text-xs font-medium"
            >
              {account ? <><span aria-hidden="true" className="grid h-6 w-6 place-items-center rounded-full bg-rose-700 text-white">{initials}</span><bdi className="max-w-[8rem] truncate max-sm:sr-only">{account.display_name}</bdi></> : sessionChecked ? t('nav.login') : '…'}
            </Link>

            <a
              href="#contact"
              className="tm-lp-cta-crimson hidden sm:inline-flex h-8 items-center justify-center rounded-[9px] px-4 text-xs font-semibold"
            >
              {t('nav.requestDemo')}
            </a>
          </div>
        </header>
      </div>

      {/* Upper-Two-Thirds Full-Bleed Cinematic Hero (starts at y=0 behind floating navbar) */}
      <section aria-label="TaqaMind Cinematic Hero" className="relative">
        <CinematicVideoPlayer
          src={BRAND_MEDIA.videoSrc}
          backgroundSrc={BRAND_MEDIA.silentVideoSrc}
          poster={BRAND_MEDIA.poster}
          title={isAr ? 'الفيديو الرئيسي لمنصة طاقة مايند الصناعية' : 'TaqaMind Master Industrial Intelligence Video'}
          testId="brand-master-video"
          viewerOpen={heroViewerOpen}
          onViewerOpenChange={setHeroViewerOpen}
          expandButtonClassName="bottom-20 end-6 lg:end-10"
          className="min-h-[560px] lg:min-h-[64dvh]"
        >
          <div className="mx-auto flex h-full w-full max-w-[1440px] flex-col justify-center px-5 pt-24 pb-16 sm:px-7 lg:px-10 lg:pt-24 lg:pb-20">
            <div className="max-w-[680px] space-y-4 tm-enter">
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-[11px] sm:text-xs font-semibold tracking-[0.22em] uppercase text-[#fb7185]">
                  {isAr ? 'الذكاء الصناعي المؤسسي' : 'INDUSTRIAL INTELLIGENCE'}
                </span>
                <span className="tm-crimson-rule" aria-hidden="true" />
                <span
                  className="inline-flex items-center gap-1.5 rounded-full border border-[#fb7185]/45 bg-[#240b14]/70 px-3 py-1 text-[11px] font-medium text-[#fecdd3] backdrop-blur-md"
                  style={{ boxShadow: '0 0 18px rgba(225,29,59,0.28), inset 0 1px 0 rgba(255,255,255,0.16)' }}
                >
                  <Sparkles className="h-3 w-3 text-[#ff3b5c]" aria-hidden="true" />
                  <span>{t('common.demoData')}</span>
                </span>
              </div>

              <h1 className="text-4xl sm:text-5xl lg:text-[4.25rem] font-bold tracking-[-0.036em] leading-[1.01] text-white drop-shadow-[0_6px_30px_rgba(0,0,0,0.58)]">
                {isAr ? (
                  <>
                    تنبأ. حسّن.
                    <span className="block text-[#ff3b5c] drop-shadow-[0_0_26px_rgba(225,29,59,0.44)]">
                      تحوّل صناعيًا.
                    </span>
                  </>
                ) : (
                  <>
                    Predict. Optimize.
                    <span className="block text-[#ff3b5c] drop-shadow-[0_0_26px_rgba(225,29,59,0.44)]">
                      Transform.
                    </span>
                  </>
                )}
              </h1>

              <p className="max-w-[500px] text-[15px] sm:text-[16.5px] leading-[1.55] text-[#e6ebf2] drop-shadow-[0_2px_14px_rgba(0,0,0,0.68)]">
                {isAr
                  ? 'نحوّل البيانات الصناعية إلى قرارات ذكية موثقة بالأدلة العلمية عبر الحديد والصلب والأغذية والمشروبات والغزل والنسيج.'
                  : 'Turning industrial data into intelligent, evidence-backed decisions across Iron & Steel, Food & Beverage, and Textile Manufacturing.'}
              </p>

              {/* Exact 4-CTA Liquid Glass Bar matching final Landing reference on one crisp horizontal row */}
              <div className="flex flex-wrap items-center gap-2.5 pt-2">
                <Link
                  to={account ? entry : '/gateway'}
                  data-testid="landing-explore-platform"
                  className="tm-lp-cta-crimson inline-flex h-11 items-center gap-2 rounded-[10px] px-5 text-sm font-semibold whitespace-nowrap"
                >
                  <span>{account ? choose : t('nav.explorePlatform')}</span>
                  <ArrowRight className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
                </Link>

                {!account && <Link
                  to={entry}
                  className="tm-lp-cta-glass inline-flex h-11 items-center gap-2 rounded-[10px] px-4 text-sm font-medium whitespace-nowrap"
                >
                  <span>{account ? choose : sessionChecked ? t('nav.login') : '…'}</span>
                  <ArrowRight className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
                </Link>}

                <Link
                  to="/workspace/overview"
                  className="tm-lp-cta-glass inline-flex h-11 items-center gap-2 rounded-[10px] px-4 text-sm font-medium whitespace-nowrap"
                >
                  <span>{t('nav.overview')}</span>
                </Link>

                <button
                  type="button"
                  onClick={() => setHeroViewerOpen(true)}
                  data-testid="landing-watch-full-video"
                  className="tm-lp-cta-video inline-flex h-11 items-center gap-2 rounded-[10px] px-4.5 text-sm font-medium whitespace-nowrap cursor-pointer"
                >
                  <Play className="h-3.5 w-3.5 text-[#ff3b5c]" aria-hidden="true" />
                  <span>{isAr ? 'مشاهدة الفيديو بالكامل' : 'Watch Full Video'}</span>
                </button>
              </div>
            </div>
          </div>
        </CinematicVideoPlayer>
      </section>

      {/* Lower-Positioned Inset Liquid Glass Three Industries Showcase (lower ~32% of reference viewport) */}
      <section
        id="industries"
        className="relative z-20 mx-auto -mt-8 w-full max-w-[1310px] px-4 pb-12 sm:px-6 lg:px-8 lg:pb-16"
      >
        <div className="tm-lp-showcase overflow-hidden rounded-[16px]">
          <div
            className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-3.5 sm:px-6"
            style={{ borderColor: 'rgba(255,255,255,0.10)' }}
          >
            <div className="flex items-center gap-3">
              <span className="tm-crimson-rule" aria-hidden="true" />
              <h2 className="text-lg sm:text-[1.35rem] font-bold tracking-[-0.02em] text-white">
                {isAr ? (
                  <>
                    ثلاثة قطاعات صناعية.{' '}
                    <span className="text-[#ff3b5c]">ذكاء واحد موحّد.</span>
                  </>
                ) : (
                  <>
                    Three industries.{' '}
                    <span className="text-[#ff3b5c]">One Intelligence.</span>
                  </>
                )}
              </h2>
            </div>

            <Link
              to="/gateway"
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#fb7185] hover:text-[#ff8fa3] hover:underline"
            >
              <span>{isAr ? 'فتح بوابة القطاعات التفاعلية' : 'Open interactive Industry Gateway'}</span>
              <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
            </Link>
          </div>

          <div className="grid grid-cols-1 divide-y divide-white/10 lg:grid-cols-3 lg:divide-x lg:divide-y-0">
            {SECTOR_CATALOG.map((sector) => {
              const isHovered = hoveredSector === sector.id;
              return (
                <Link
                  key={sector.id}
                  to={`/intro/${sector.id}`}
                  onMouseEnter={() => setHoveredSector(sector.id)}
                  onMouseLeave={() => setHoveredSector(null)}
                  onFocus={() => setHoveredSector(sector.id)}
                  onBlur={() => setHoveredSector(null)}
                  data-testid={`landing-sector-${sector.id}`}
                  className="group relative flex min-h-[218px] lg:min-h-[228px] flex-col justify-end overflow-hidden bg-[#0a0c10] p-4 sm:p-5 transition-all"
                >
                  <img
                    src={sector.poster}
                    alt={isAr ? sector.titleAr : sector.titleEn}
                    loading="lazy"
                    className={`absolute inset-0 h-full w-full object-cover ${SECTOR_IMG_POS[sector.id]} brightness-[1.12] contrast-[1.10] saturate-[1.16] transition-transform duration-500 group-hover:scale-105`}
                  />
                  <HoverVideoPreview
                    src={sector.silentVideoSrc}
                    poster={sector.poster}
                    active={isHovered && !reducedMotion}
                    className="absolute inset-0 h-full w-full object-cover object-center brightness-[1.10] contrast-[1.09] saturate-[1.14]"
                  />
                  <div
                    aria-hidden="true"
                    className="absolute inset-0"
                    style={{
                      background:
                        'linear-gradient(180deg, transparent 0%, transparent 45%, rgba(8,10,14,0.68) 74%, rgba(8,10,14,0.95) 100%)',
                    }}
                  />
                  <div
                    aria-hidden="true"
                    className="pointer-events-none absolute inset-0 opacity-70 transition-opacity duration-300 group-hover:opacity-100"
                    style={{
                      background:
                        'radial-gradient(ellipse 65% 38% at 50% 100%, rgba(225,29,59,0.20) 0%, transparent 72%)',
                    }}
                  />
                  <div className="relative z-10 space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <SectorIcon id={sector.id} />
                        <h3 className="text-[16px] font-bold text-white drop-shadow-[0_2px_8px_rgba(0,0,0,0.75)]">
                          {isAr ? sector.titleAr : sector.titleEn}
                        </h3>
                      </div>
                      <span className="tm-glass-control flex h-7 w-7 items-center justify-center rounded-full text-white">
                        <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                      </span>
                    </div>
                    <p className="text-[11.5px] leading-snug text-[#e2e7ef]">
                      {isAr ? sector.taglineAr : sector.taglineEn}
                    </p>
                  </div>
                </Link>
              );
            })}
          </div>
        </div>
      </section>

      {/* Platform Capabilities — Four Integrated Scientific Engines */}
      <section id="platform" className="mx-auto w-full max-w-[1360px] px-4 py-8 sm:px-6 lg:px-8 lg:py-12">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-1.5">
            <span className="text-xs font-semibold uppercase tracking-[0.16em]" style={{ color: 'var(--brand-text)' }}>
              {isAr ? 'قدرات المنصة العلمية' : 'PLATFORM CAPABILITIES'}
            </span>
            <h2 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
              {isAr ? 'أربعة محركات علمية مترابطة لدعم القرار الصناعي' : 'Four Coupled Scientific Engines'}
            </h2>
          </div>
          <StatusBadge
            tone="info"
            label={isAr ? 'حوكمة علمية بدون ادعاء تشغيل آلي' : 'Governed Decision Support — Zero Auto-Actuation'}
          />
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          {capabilities.map((cap) => (
            <Card key={cap.code} className="tm-card-interactive flex flex-col justify-between">
              <CardHeader>
                <div className="space-y-2">
                  <div className="flex items-center gap-2">
                    <span className="tm-icon-well h-9 w-9">{cap.icon}</span>
                    <span
                      className="rounded-[var(--radius-sm)] border px-2 py-0.5 font-mono text-[11px] font-semibold"
                      style={{
                        backgroundColor: 'var(--surface-elevated)',
                        borderColor: 'var(--border)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      {cap.code}
                    </span>
                  </div>
                  <CardTitle>{isAr ? cap.titleAr : cap.titleEn}</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="flex flex-1 flex-col justify-between gap-4">
                <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                  {isAr ? cap.descAr : cap.descEn}
                </p>
                <Link
                  to={cap.to}
                  className="inline-flex items-center gap-1.5 text-xs font-semibold hover:underline"
                  style={{ color: 'var(--brand-text)' }}
                >
                  <span>{isAr ? 'استعراض مساحة العمل التجريبية' : 'Open demo workspace'}</span>
                  <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                </Link>
              </CardContent>
            </Card>
          ))}
        </div>
      </section>

      {/* About TaqaMind + Contact / Request Demo Experience */}
      <section id="about" className="mx-auto w-full max-w-[1360px] px-4 py-10 sm:px-6 lg:px-8 lg:py-14">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <Card className="lg:col-span-6">
            <CardHeader>
              <div className="space-y-1">
                <span className="text-xs font-semibold uppercase tracking-[0.14em]" style={{ color: 'var(--brand-text)' }}>
                  {t('nav.about')}
                </span>
                <CardTitle className="text-xl">
                  {isAr ? 'هندسة ذكاء صناعي قابلة للتدقيق والمساءلة' : 'Auditable Industrial Enterprise Architecture'}
                </CardTitle>
                <CardDescription>
                  {isAr
                    ? 'صُممت منصة طاقة مايند للفصل الصارم بين التنبؤ العلمي والتقييم المالي والمراجعة التشغيلية البشرية.'
                    : 'TaqaMind is architected around verifiable data readiness, isolated tenant security, and accountable human decision governance.'}
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent className="space-y-3">
              {[
                {
                  en: 'Strict multi-tenant and factory-level Row-Level Security (RLS) enforcement on the Backend.',
                  ar: 'عزل كامل متعدد المستأجرين وعلى مستوى المصانع عبر سياسات RLS على الخادم.',
                },
                {
                  en: 'Explicit scientific abstention (predicted_value: null) whenever inputs fall outside safe envelopes.',
                  ar: 'امتناع علمي صريح (القيمة NULL وليست صفرًا) عندما تخرج المدخلات عن نطاق الموثوقية.',
                },
                {
                  en: 'Exact Decimal monetary accounting separating indicative estimates from observed plant savings.',
                  ar: 'حسابات مالية عشرية دقيقة تفصل بوضوح بين التقديرات الاسترشادية والوفورات الفعلية.',
                },
                {
                  en: 'Mandatory human operational review with zero automatic actuation on factory hardware.',
                  ar: 'مراجعة تشغيلية بشرية إلزامية دون أي تحكم أو تشغيل آلي لمعدات المصنع.',
                },
              ].map((item, idx) => (
                <div
                  key={idx}
                  className="flex items-start gap-2.5 rounded-[var(--radius-btn)] border p-3 text-xs leading-relaxed"
                  style={{
                    backgroundColor: 'var(--surface-subtle)',
                    borderColor: 'var(--border)',
                    color: 'var(--text-primary)',
                  }}
                >
                  <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" style={{ color: 'var(--status-success)' }} aria-hidden="true" />
                  <span>{isAr ? item.ar : item.en}</span>
                </div>
              ))}
            </CardContent>
          </Card>

          <Card id="contact" className="lg:col-span-6">
            <CardHeader>
              <div className="space-y-1">
                <span className="text-xs font-semibold uppercase tracking-[0.14em]" style={{ color: 'var(--brand-text)' }}>
                  {t('nav.contact')}
                </span>
                <CardTitle className="text-xl">
                  {isAr ? 'طلب عرض توضيحي للمؤسسة (معاينة محلية)' : 'Request an Enterprise Walkthrough (Demo Preview)'}
                </CardTitle>
                <CardDescription>
                  {isAr
                    ? 'نموذج تفاعلي محلي للتحقق من تجربة الطلب — لا يتم إرسال بيانات لأي خدمة خارجية في وضع المعاينة.'
                    : 'Interactive local preview form — no external submission service is invoked during isolated frontend review.'}
                </CardDescription>
              </div>
            </CardHeader>
            <CardContent>
              {contactSubmitted ? (
                <div
                  role="status"
                  className="rounded-[var(--radius-btn)] border p-4 space-y-2"
                  style={{
                    backgroundColor: 'var(--status-success-bg)',
                    borderColor: 'var(--status-success-border)',
                  }}
                >
                  <div className="flex items-center gap-2 font-semibold text-sm" style={{ color: 'var(--status-success)' }}>
                    <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                    <span>
                      {isAr ? 'تم تسجيل طلب العرض التوضيحي محليًا (وضع معاينة)' : 'Walkthrough Request Validated (Local Demo Preview)'}
                    </span>
                  </div>
                  <p className="text-xs leading-relaxed" style={{ color: 'var(--text-primary)' }}>
                    {isAr
                      ? `شكرًا ${contactName} (${contactOrg}). لم يتم إرسال أي طلب شبكي خارجي؛ يمكنك استكشاف المنصة التفاعلية فورًا.`
                      : `Thank you, ${contactName} (${contactOrg}). No external network submission was sent; you can continue directly into the interactive demo platform.`}
                  </p>
                  <div className="flex flex-wrap gap-2 pt-2">
                    <Link
                      to="/gateway"
                      className="tm-lp-cta-crimson inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-btn)] px-4 text-xs font-semibold"
                    >
                      <span>{account ? choose : t('nav.explorePlatform')}</span>
                      <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                    </Link>
                    <Button variant="secondary" size="sm" onClick={() => setContactSubmitted(false)}>
                      {isAr ? 'تعديل النموذج' : 'Reset form'}
                    </Button>
                  </div>
                </div>
              ) : (
                <form onSubmit={handleDemoRequest} className="space-y-3.5" noValidate>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <Input
                      label={isAr ? 'الاسم الكامل' : 'Full name'}
                      placeholder={isAr ? 'مثال: م. أحمد منصور' : 'e.g. Ahmed Mansour'}
                      value={contactName}
                      onChange={(e) => setContactName(e.target.value)}
                      required
                    />
                    <Input
                      label={isAr ? 'المؤسسة الصناعية' : 'Industrial organization'}
                      placeholder={isAr ? 'مجموعة النور الصناعية' : 'Al Nour Industrial Group'}
                      value={contactOrg}
                      onChange={(e) => setContactOrg(e.target.value)}
                      required
                    />
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <Input
                      type="email"
                      label={isAr ? 'البريد الإلكتروني للعمل' : 'Work email'}
                      placeholder="name@company.com"
                      value={contactEmail}
                      onChange={(e) => setContactEmail(e.target.value)}
                      required
                    />
                    <div className="flex flex-col gap-1.5">
                      <label htmlFor="contact-sector" className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                        {isAr ? 'القطاع المستهدف' : 'Primary industry'}
                      </label>
                      <select
                        id="contact-sector"
                        value={contactSector}
                        onChange={(e) => setContactSector(e.target.value as SectorId)}
                        className="h-9 rounded-[var(--radius-btn)] border px-3 text-sm"
                        style={{
                          backgroundColor: 'var(--surface-subtle)',
                          borderColor: 'var(--border)',
                          color: 'var(--text-primary)',
                        }}
                      >
                        <option value="iron">{t('sectors.iron')}</option>
                        <option value="food_beverage">{t('sectors.food_beverage')}</option>
                        <option value="textile">{t('sectors.textile')}</option>
                      </select>
                    </div>
                  </div>
                  {contactError && (
                    <p role="alert" className="text-xs font-medium" style={{ color: 'var(--status-error)' }}>
                      {contactError}
                    </p>
                  )}
                  <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                    <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                      {isAr ? 'معاينة محلية بدون إرسال خارجي' : 'Local validation only — no external form service'}
                    </span>
                    <Button type="submit" variant="primary" size="md">
                      <span>{t('nav.requestDemo')}</span>
                      <ArrowRight className="h-3.5 w-3.5 rtl:rotate-180" aria-hidden="true" />
                    </Button>
                  </div>
                </form>
              )}
            </CardContent>
          </Card>
        </div>
      </section>

      {/* Executive Footer */}
      <footer
        className="mt-auto border-t py-8"
        style={{
          backgroundColor: 'var(--surface)',
          borderColor: 'var(--border)',
        }}
      >
        <div className="mx-auto flex max-w-[1360px] flex-wrap items-center justify-between gap-6 px-4 sm:px-6 lg:px-8">
          <div className="space-y-2">
            <TaqaMindLogo showSubtitle />
            <p className="text-xs max-w-md" style={{ color: 'var(--text-secondary)' }}>
              {t('common.demoDataNotice')}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-4 text-xs" style={{ color: 'var(--text-secondary)' }}>
            <Link to={entry} className="hover:underline">{account ? choose : sessionChecked ? t('nav.login') : '…'}</Link>
            <Link to="/gateway" className="hover:underline">{t('nav.gateway')}</Link>
            <Link to="/intro/iron" className="hover:underline">{t('sectors.iron')}</Link>
            <Link to="/intro/food_beverage" className="hover:underline">{t('sectors.food_beverage')}</Link>
            <Link to="/intro/textile" className="hover:underline">{t('sectors.textile')}</Link>
            <Link to="/workspace/overview" className="inline-flex items-center gap-1 font-semibold hover:underline" style={{ color: 'var(--brand-text)' }}>
              <Factory className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{t('nav.overview')}</span>
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
