import './login.css';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Eye,
  EyeOff,
  Flame,
  Languages,
  Layers,
  Lock,
  LogOut,
  Mail,
  Milk,
  Moon,
  ShieldAlert,
  Sparkles,
  Sun,
} from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { TaqaMindApiError } from '@/api/client';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { usePreferences } from '@/app/providers/PreferencesProvider';
import { useTheme } from '@/app/providers/ThemeProvider';
import { Dialog } from '@/components/ui/Dialog';
import { TaqaMindLogo } from '@/components/ui/TaqaMindLogo';

function MicrosoftIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 21 21" aria-hidden="true" className="shrink-0">
      <rect x="1" y="1" width="9" height="9" fill="#F25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7FBA00" />
      <rect x="1" y="11" width="9" height="9" fill="#00A4EF" />
      <rect x="11" y="11" width="9" height="9" fill="#FFB900" />
    </svg>
  );
}

function GoogleIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" className="shrink-0">
      <path
        fill="#4285F4"
        d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47a5.54 5.54 0 0 1-2.4 3.63v3h3.88c2.27-2.09 3.54-5.17 3.54-8.87Z"
      />
      <path
        fill="#34A853"
        d="M12 24c3.24 0 5.95-1.07 7.94-2.9l-3.88-3c-1.07.72-2.45 1.15-4.06 1.15-3.12 0-5.77-2.11-6.72-4.95H1.28v3.1A12 12 0 0 0 12 24Z"
      />
      <path
        fill="#FBBC05"
        d="M5.28 14.3a7.17 7.17 0 0 1 0-4.6V6.6H1.28a12 12 0 0 0 0 10.8l4-3.1Z"
      />
      <path
        fill="#EA4335"
        d="M12 4.75c1.76 0 3.35.61 4.6 1.8l3.44-3.44C17.95 1.19 15.24 0 12 0A12 12 0 0 0 1.28 6.6l4 3.1c.95-2.84 3.6-4.95 6.72-4.95Z"
      />
    </svg>
  );
}

export function LoginPage() {
  const { t } = useTranslation();
  const { locale, toggleLocale } = useLocale();
  const { resolvedTheme, toggleTheme } = useTheme();
  const { signInDemo } = usePreferences();
  const {
    runtimeMode,
    setRuntimeMode,
    backendReachable,
    session,
    authError,
    loginLive,
    logoutLive,
  } = useLiveApi();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const isAr = locale === 'ar';
  const isLive = runtimeMode === 'live';
  const accountHome = '/';

  const [email, setEmail] = useState(() => (isLive ? '' : 'demo.user@taqamind.ai'));
  const [password, setPassword] = useState(() => (isLive ? '' : 'TaqaMind#Demo2026'));
  const [rememberMe, setRememberMe] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [sessionExpired, setSessionExpired] = useState(() => searchParams.get('expired') === '1');
  const [recoveryOpen, setRecoveryOpen] = useState(false);

  const handleModeSwitch = (target: 'live' | 'demo') => {
    setErrorMsg(null);
    setRuntimeMode(target);
    if (target === 'live') {
      if (email === 'demo.user@taqamind.ai') setEmail('');
      if (password === 'TaqaMind#Demo2026') setPassword('');
    } else {
      if (!email) setEmail('demo.user@taqamind.ai');
      if (!password) setPassword('TaqaMind#Demo2026');
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setSessionExpired(false);

    if (isLive) {
      if (!email.trim()) {
        setErrorMsg(isAr ? 'يرجى إدخال البريد الإلكتروني أو معرف المستخدم.' : 'Please enter your identifier or email.');
        return;
      }
      if (!password) {
        setErrorMsg(isAr ? 'يرجى إدخال كلمة المرور.' : 'Please enter your password.');
        return;
      }
      setLoading(true);
      try {
        await loginLive({
          identifier: email.trim(),
          password,
        });
        setPassword('');
        void navigate(accountHome, { replace: true });
      } catch (err) {
        if (err instanceof TaqaMindApiError) {
          setErrorMsg(`HTTP ${err.status} (${err.code}): ${err.detail}`);
        } else {
          setErrorMsg(
            isAr
              ? 'تعذّر الاتصال بالخادم الخلفي على /api/v1/auth/login.'
              : 'Unable to reach /api/v1/auth/login. Verify the HTTPS backend proxy is running.',
          );
        }
      } finally {
        setLoading(false);
      }
      return;
    }

    if (!email.trim() || !email.includes('@')) {
      setErrorMsg(isAr ? 'يرجى إدخال بريد إلكتروني صالح.' : 'Please enter a valid work email address.');
      return;
    }
    if (password.length < 6) {
      setErrorMsg(
        isAr
          ? 'يجب أن تتكون كلمة المرور من 6 أحرف على الأقل.'
          : 'Password must be at least 6 characters.',
      );
      return;
    }

    setLoading(true);
    window.setTimeout(() => {
      if (email.toLowerCase().includes('error') || password === 'wrong') {
        setLoading(false);
        setErrorMsg(
          isAr
            ? 'تعذّر التحقق من بيانات المعاينة (حالة خطأ محاكاة). استخدم demo.user@taqamind.ai للمعاينة.'
            : 'Simulated authentication error state. Use demo.user@taqamind.ai to continue the isolated demo journey.',
        );
        return;
      }
      signInDemo(email);
      setLoading(false);
      void navigate('/gateway');
    }, 320);
  };

  return (
    <div className="tm-auth-stage relative flex min-h-dvh w-full flex-col overflow-x-clip">
      {/* Diagonal Luminous Crimson Split Beam separating 65% Left Showcase from 35% Right Auth Panel */}
      <svg
        aria-hidden="true"
        viewBox="0 0 1600 900"
        preserveAspectRatio="none"
        className="pointer-events-none fixed inset-0 hidden h-full w-full lg:block z-0"
      >
        <defs>
          <linearGradient id="tmAuthSplitGrad" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#ff3b5c" stopOpacity="0.92" />
            <stop offset="45%" stopColor="#e11d3b" stopOpacity="0.72" />
            <stop offset="100%" stopColor="#9f1239" stopOpacity="0.32" />
          </linearGradient>
          <linearGradient id="tmAuthRightFill" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#12141c" stopOpacity="0.94" />
            <stop offset="100%" stopColor="#0a0c11" stopOpacity="0.98" />
          </linearGradient>
          <linearGradient id="tmAuthCrimsonWash" x1="100%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#e11d3b" stopOpacity="0.34" />
            <stop offset="42%" stopColor="#9f1239" stopOpacity="0.08" />
            <stop offset="100%" stopColor="#090b10" stopOpacity="0" />
          </linearGradient>
          <filter id="tmAuthBeamGlow" x="-20%" y="-5%" width="140%" height="110%">
            <feGaussianBlur stdDeviation="7" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>
        {/* Subtle crimson glow wedge on left side of the diagonal split */}
        <polygon points="940,0 1126,0 924,900 760,900" fill="url(#tmAuthCrimsonWash)" />
        {/* Darker graphite right-hand auth backdrop */}
        {resolvedTheme === 'dark' && (
          <polygon points="1126,0 1600,0 1600,900 924,900" fill="url(#tmAuthRightFill)" />
        )}
        {/* Crisp luminous crimson diagonal dividing line */}
        <line
          x1="1126"
          y1="0"
          x2="924"
          y2="900"
          stroke="url(#tmAuthSplitGrad)"
          strokeWidth="2.5"
          filter="url(#tmAuthBeamGlow)"
        />
      </svg>

      {/* Top Floating Liquid Glass Navigation Bar spanning across the entire Login page */}
      <div className="relative z-30 mx-auto w-full max-w-[1480px] px-4 pt-3.5 sm:px-6 lg:px-9">
        <header className="tm-auth-nav flex h-[56px] items-center justify-between gap-3 rounded-[14px] px-4 sm:px-5">
          <Link to="/" className="shrink-0">
            <TaqaMindLogo showSubtitle />
          </Link>

          <nav
            aria-label={t('nav.publicLabel')}
            className="hidden lg:flex items-center gap-7 text-[13px] font-medium"
          >
            <Link to="/#platform" className="transition-colors hover:text-[#ff4d6d]" style={{ color: 'var(--text-primary)' }}>
              {t('nav.platform')}
            </Link>
            <Link to="/#industries" className="transition-colors hover:text-[#ff4d6d]" style={{ color: 'var(--text-primary)' }}>
              {t('nav.industries')}
            </Link>
            <Link to="/#about" className="transition-colors hover:text-[#ff4d6d]" style={{ color: 'var(--text-primary)' }}>
              {t('nav.about')}
            </Link>
            <Link to="/#contact" className="transition-colors hover:text-[#ff4d6d]" style={{ color: 'var(--text-primary)' }}>
              {t('nav.contact')}
            </Link>
          </nav>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={toggleLocale}
              title={isAr ? t('common.language.switchToEn') : t('common.language.switchToAr')}
              data-testid="lang-toggle"
              className="tm-glass-pill inline-flex h-8 items-center gap-1.5 !rounded-full px-3 text-xs font-medium cursor-pointer"
              style={{ color: 'var(--text-primary)' }}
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
              className="tm-glass-pill inline-flex h-8 w-8 items-center justify-center !rounded-full cursor-pointer"
              style={{ color: 'var(--text-primary)' }}
            >
              {resolvedTheme === 'dark' ? (
                <Sun className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Moon className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>

            <Link
              to="/#contact"
              className="tm-auth-submit hidden sm:inline-flex h-8 items-center justify-center rounded-[9px] px-4 text-xs font-semibold"
            >
              {t('nav.requestDemo')}
            </Link>
          </div>
        </header>
      </div>

      {/* Main 65% Left Branding + Bounded Showcase / 35% Right Authentication Grid (100% inside viewport) */}
      <div className="relative z-10 mx-auto grid w-full max-w-[1480px] flex-1 grid-cols-1 items-start gap-8 px-4 py-5 sm:px-6 lg:grid-cols-12 lg:items-center lg:gap-6 lg:px-9 lg:py-4">
        {/* LEFT 65% (~col-span-8): Branding Copy + Bounded Rounded 3-Panel Diagonal Industrial Showcase */}
        <section
          aria-label="TaqaMind Industrial Showcase"
          className="hidden lg:flex lg:col-span-8 flex-col justify-center gap-5 pe-4 xl:pe-10 lg:-mt-4 tm-enter"
        >
          <div className="space-y-2.5 max-w-xl ps-2">
            <div className="flex items-center gap-3">
              <span className="text-[11px] font-semibold tracking-[0.22em] uppercase text-[#fb7185]">
                {isAr ? 'الذكاء الصناعي المؤسسي' : 'INDUSTRIAL INTELLIGENCE'}
              </span>
              <span className="tm-crimson-rule" aria-hidden="true" />
              <span
                className="inline-flex items-center gap-1.5 rounded-full border border-[#fb7185]/45 bg-[#230c14]/75 px-2.5 py-0.5 text-[11px] font-medium text-[#fecdd3] backdrop-blur-md"
              >
                <Sparkles className="h-3 w-3 text-[#ff3b5c]" aria-hidden="true" />
                <span>{isLive ? (isAr ? 'اتصال خلفي حي · أكاديمي' : (import.meta.env.VITE_UPLOAD_PROFILE==='bakery_science' ? 'Live API · Local Bakery' : 'Live API · Synthetic')) : t('common.demoData')}</span>
              </span>
            </div>

            <h2
              className="text-4xl xl:text-[3.35rem] font-bold tracking-[-0.035em] leading-[1.02]"
              style={{ color: 'var(--text-primary)' }}
            >
              {isAr ? (
                <>
                  تنبأ. حسّن.
                  <span className="block text-[#ff3b5c]">تحوّل صناعيًا.</span>
                </>
              ) : (
                <>
                  Predict. Optimize.
                  <span className="block text-[#ff3b5c]">Transform.</span>
                </>
              )}
            </h2>

            <p className="text-sm xl:text-[15px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              {isAr
                ? 'نحوّل البيانات الصناعية إلى قرارات ذكية موثقة بالأدلة العلمية عبر الحديد والصلب والأغذية والمشروبات والغزل والنسيج.'
                : 'Turning industrial data into intelligent, evidence-backed decisions across Iron & Steel, Food & Beverage, and Textile Manufacturing.'}
            </p>
          </div>

          {/* Bounded Rounded 3-Panel Diagonal Industrial Showcase Card (matches new Login reference) */}
          <div className="relative w-full max-w-[880px]">
            <div className="tm-auth-showcase relative h-[325px] xl:h-[385px] w-full overflow-hidden">
              {/* Panel 1: Iron & Steel — properly framed horizontal steel bar inside left diagonal slice */}
              <Link
                to="/intro/iron"
                aria-label={t('sectors.iron')}
                className="group absolute inset-0"
                style={{ clipPath: 'polygon(0% 0%, 40% 0%, 29% 100%, 0% 100%)' }}
              >
                <div className="absolute inset-y-0 start-0 w-[44%] overflow-hidden bg-[#0b0d11]">
                  <img
                    src="/media/posters/iron.webp"
                    alt={t('sectors.iron')}
                    className="h-full w-full object-cover object-[34%_48%] brightness-[1.14] contrast-[1.12] saturate-[1.16] transition-transform duration-500 group-hover:scale-105"
                  />
                </div>
                <div
                  aria-hidden="true"
                  className="absolute inset-0"
                  style={{
                    background:
                      'linear-gradient(180deg, rgba(8,10,14,0.12) 0%, transparent 40%, rgba(8,10,14,0.72) 72%, rgba(8,10,14,0.96) 100%)',
                  }}
                />
              </Link>

              {/* Panel 2: Food & Beverage — recognizable orange juice bottle & orange slice centered in middle diagonal slice */}
              <Link
                to="/intro/food_beverage"
                aria-label={t('sectors.food_beverage')}
                className="group absolute inset-0"
                style={{ clipPath: 'polygon(40% 0%, 72.5% 0%, 61.5% 100%, 29% 100%)' }}
              >
                <div className="absolute inset-y-0 start-[27%] w-[48%] overflow-hidden bg-[#0b0d11]">
                  <img
                    src="/media/posters/food-beverage.webp"
                    alt={t('sectors.food_beverage')}
                    className="h-full w-full object-cover object-[50%_42%] brightness-[1.12] contrast-[1.10] saturate-[1.16] transition-transform duration-500 group-hover:scale-105"
                  />
                </div>
                <div
                  aria-hidden="true"
                  className="absolute inset-0"
                  style={{
                    background:
                      'linear-gradient(180deg, rgba(8,10,14,0.10) 0%, transparent 42%, rgba(8,10,14,0.70) 74%, rgba(8,10,14,0.96) 100%)',
                  }}
                />
              </Link>

              {/* Panel 3: Textile Manufacturing — cleanly framed white crew-neck cotton shirt in right diagonal slice */}
              <Link
                to="/intro/textile"
                aria-label={t('sectors.textile')}
                className="group absolute inset-0"
                style={{ clipPath: 'polygon(72.5% 0%, 100% 0%, 100% 100%, 61.5% 100%)' }}
              >
                <div className="absolute inset-y-0 end-0 w-[43%] overflow-hidden bg-[#0b0d11]">
                  <img
                    src="/media/posters/textile.webp"
                    alt={t('sectors.textile')}
                    className="h-full w-full object-cover object-[50%_18%] brightness-[1.08] contrast-[1.08] saturate-[1.10] transition-transform duration-500 group-hover:scale-105"
                  />
                </div>
                <div
                  aria-hidden="true"
                  className="absolute inset-0"
                  style={{
                    background:
                      'linear-gradient(180deg, rgba(8,10,14,0.10) 0%, transparent 42%, rgba(8,10,14,0.72) 74%, rgba(8,10,14,0.96) 100%)',
                  }}
                />
              </Link>

              {/* Illuminated Diagonal Crimson Panel Dividers inside the bounded showcase card */}
              <svg
                aria-hidden="true"
                viewBox="0 0 1000 400"
                preserveAspectRatio="none"
                className="pointer-events-none absolute inset-0 z-10 h-full w-full"
              >
                <defs>
                  <linearGradient id="tmCardSeam" x1="0%" y1="0%" x2="0%" y2="100%">
                    <stop offset="0%" stopColor="#ff4d6d" stopOpacity="0.95" />
                    <stop offset="55%" stopColor="#e11d3b" stopOpacity="0.88" />
                    <stop offset="100%" stopColor="#ff4d6d" stopOpacity="0.65" />
                  </linearGradient>
                </defs>
                <line x1="400" y1="0" x2="290" y2="400" stroke="url(#tmCardSeam)" strokeWidth="2.5" />
                <line x1="725" y1="0" x2="615" y2="400" stroke="url(#tmCardSeam)" strokeWidth="2.5" />
              </svg>

              {/* Bottom Sector Captions & Circular Arrows cleanly aligned inside each diagonal panel */}
              <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20 grid grid-cols-3 gap-3 px-4 pb-4">
                <div className="space-y-1 pe-4">
                  <div className="flex items-center gap-1.5">
                    <Flame className="h-4 w-4 shrink-0 text-[#ff3b5c]" aria-hidden="true" />
                    <span className="text-[14px] font-bold text-white drop-shadow">
                      {isAr ? 'الحديد والصلب' : 'Iron & Steel'}
                    </span>
                  </div>
                  <div className="flex items-end justify-between gap-2">
                    <p className="text-[10.5px] leading-snug text-[#d8dfe9]">
                      {isAr ? 'من المواد الخام إلى قيمة أعلى وكفاءة.' : 'From raw materials to higher value and efficiency.'}
                    </p>
                    <span className="tm-glass-control flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-white">
                      <ArrowRight className="h-3 w-3 rtl:rotate-180" aria-hidden="true" />
                    </span>
                  </div>
                </div>

                <div className="space-y-1 px-2">
                  <div className="flex items-center gap-1.5">
                    <Milk className="h-4 w-4 shrink-0 text-[#ff3b5c]" aria-hidden="true" />
                    <span className="text-[14px] font-bold text-white drop-shadow">
                      {isAr ? 'الأغذية والمشروبات' : 'Food & Beverage'}
                    </span>
                  </div>
                  <div className="flex items-end justify-between gap-2">
                    <p className="text-[10.5px] leading-snug text-[#d8dfe9]">
                      {isAr ? 'إنتاج مدفوع بالبيانات وتحسين الجودة.' : 'Data-driven production, quality and resource optimization.'}
                    </p>
                    <span className="tm-glass-control flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-white">
                      <ArrowRight className="h-3 w-3 rtl:rotate-180" aria-hidden="true" />
                    </span>
                  </div>
                </div>

                <div className="space-y-1 ps-3">
                  <div className="flex items-center gap-1.5">
                    <Layers className="h-4 w-4 shrink-0 text-[#ff3b5c]" aria-hidden="true" />
                    <span className="text-[14px] font-bold text-white drop-shadow">
                      {isAr ? 'صناعة الغزل والنسيج' : 'Textile Manufacturing'}
                    </span>
                  </div>
                  <div className="flex items-end justify-between gap-2">
                    <p className="text-[10.5px] leading-snug text-[#d8dfe9]">
                      {isAr ? 'إنتاج أذكى وجودة أعلى وهدر أقل.' : 'Smarter production, higher quality and lower waste.'}
                    </p>
                    <span className="tm-glass-control flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-white">
                      <ArrowRight className="h-3 w-3 rtl:rotate-180" aria-hidden="true" />
                    </span>
                  </div>
                </div>
              </div>
            </div>

            {/* Subtle Studio Floor Reflection directly beneath the showcase card */}
            <div
              aria-hidden="true"
              className="pointer-events-none mx-auto mt-1 h-7 w-[92%] rounded-full blur-xl opacity-65"
              style={{
                background:
                  'linear-gradient(90deg, rgba(225,29,59,0.48) 0%, rgba(255,155,70,0.22) 48%, rgba(225,29,59,0.44) 86%, transparent 100%)',
              }}
            />
          </div>
        </section>

        {/* RIGHT 35% (~col-span-4): Compact Full-Viewport Authentication Form matching new Login reference */}
        <section
          aria-label={isAr ? 'تسجيل الدخول' : 'Authentication'}
          className="flex flex-col justify-center lg:col-span-4 lg:ps-8 xl:ps-10 tm-enter"
        >
          <div className="mx-auto w-full max-w-[400px] lg:ms-auto lg:me-2 space-y-4">
            <div className="space-y-3">
              <TaqaMindLogo showSubtitle />
              <div className="space-y-1">
                <h1
                  className="text-[1.85rem] xl:text-[2rem] font-bold tracking-[-0.025em] leading-tight"
                  style={{ color: 'var(--text-primary)' }}
                >
                  {isAr ? 'مرحبًا بعودتك' : 'Welcome back'}
                </h1>
                <p className="text-xs sm:text-[13px]" style={{ color: 'var(--text-secondary)' }}>
                  {isLive
                    ? isAr
                      ? 'استخدم بيانات الدخول اللي استلمتها من مسؤول المصنع.'
                      : 'Use the sign-in details supplied by your factory administrator.'
                    : isAr
                      ? 'سجّل الدخول إلى حساب طاقة مايند (معاينة معزولة)'
                      : 'Sign in to your TaqaMind account'}
                </p>
              </div>

              {/* Clean Live API vs Isolated Demo Mode Switch */}
              <div className="flex items-center justify-between gap-2">
                <div
                  role="group"
                  aria-label="Runtime connection mode"
                  className="inline-flex rounded-[9px] border p-0.5 text-[11px]"
                  style={{ borderColor: 'var(--border)', backgroundColor: 'rgba(255,255,255,0.03)' }}
                >
                  <button
                    type="button"
                    onClick={() => handleModeSwitch('live')}
                    data-testid="login-mode-live"
                    className={`rounded-[7px] px-2.5 py-1 font-semibold transition-colors cursor-pointer ${
                      isLive ? 'bg-[#e11d3b] text-white' : 'text-[var(--text-secondary)] hover:text-white'
                    }`}
                  >
                    {isAr ? 'حساب المصنع' : 'Factory account'}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleModeSwitch('demo')}
                    data-testid="login-mode-demo"
                    className={`rounded-[7px] px-2.5 py-1 font-semibold transition-colors cursor-pointer ${
                      !isLive ? 'bg-[#e11d3b] text-white' : 'text-[var(--text-secondary)] hover:text-white'
                    }`}
                  >
                    {isAr ? 'معاينة معزولة' : 'Isolated Demo'}
                  </button>
                </div>

                {backendReachable !== null && (
                  <span
                    className="text-[10.5px] font-medium"
                    style={{ color: backendReachable ? 'var(--status-success)' : 'var(--text-secondary)' }}
                  >
                    {backendReachable
                      ? isAr
                        ? 'الخادم متصل'
                        : 'Connected'
                      : isAr
                        ? 'الخادم غير متصل'
                        : 'Offline'}
                  </span>
                )}
              </div>
            </div>

            {isLive && session && (
              <div
                data-testid="login-active-session-banner"
                className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border p-2.5 text-xs"
                style={{
                  backgroundColor: 'var(--status-success-bg)',
                  borderColor: 'var(--status-success-border)',
                  color: 'var(--status-success)',
                }}
              >
                <span className="flex items-center gap-2 font-medium">
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>
                    {isAr ? `جلسة نشطة: ${session.display_name}` : `Signed in: ${session.display_name}`}
                  </span>
                </span>
                <div className="flex items-center gap-2">
                  <Link
                    to={accountHome}
                    className="underline font-semibold"
                  >
                    {isAr ? 'متابعة' : 'Continue'}
                  </Link>
                  <button
                    type="button"
                    onClick={() => void logoutLive()}
                    data-testid="login-switch-user-logout"
                    className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] font-medium cursor-pointer"
                    style={{ borderColor: 'var(--status-success-border)' }}
                  >
                    <LogOut className="h-3 w-3" aria-hidden="true" />
                    <span>{isAr ? 'خروج / تبديل' : 'Sign Out'}</span>
                  </button>
                </div>
              </div>
            )}

            {(sessionExpired || (isLive && authError && !errorMsg)) && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-[10px] border p-2.5 text-xs"
                style={{
                  backgroundColor: 'var(--status-warning-bg)',
                  borderColor: 'var(--status-warning-border)',
                  color: 'var(--status-warning)',
                }}
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>
                  {isLive && authError
                    ? authError
                    : isAr
                      ? 'انتهت صلاحية الجلسة. يرجى تسجيل الدخول مجددًا.'
                      : 'Session expired. Please sign in again.'}
                </span>
              </div>
            )}

            {errorMsg && (
              <div
                role="alert"
                data-testid="login-error-alert"
                className="flex items-start gap-2 rounded-[10px] border p-2.5 text-xs"
                style={{
                  backgroundColor: 'var(--status-error-bg)',
                  borderColor: 'var(--status-error-border)',
                  color: 'var(--status-error)',
                }}
              >
                <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{errorMsg}</span>
              </div>
            )}

            <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3" noValidate>
              <div className="space-y-1">
                <label htmlFor="login-email" className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {isLive ? (isAr ? 'معرف المستخدم / البريد' : 'Identifier / Email') : isAr ? 'البريد الإلكتروني' : 'Email'}
                </label>
                <div className="relative">
                  <Mail
                    className="pointer-events-none absolute top-1/2 start-3.5 h-4 w-4 -translate-y-1/2"
                    style={{ color: 'var(--text-secondary)' }}
                    aria-hidden="true"
                  />
                  <input
                    id="login-email"
                    data-testid="login-email"
                    type="text"
                    autoComplete="username"
                    placeholder={isAr ? 'أدخل بريدك الإلكتروني أو المعرف' : 'Enter your identifier or email'}
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="tm-auth-input h-10 w-full rounded-[10px] ps-10 pe-3.5 text-sm outline-none"
                  />
                </div>
              </div>

              <div className="space-y-1">
                <label htmlFor="login-password" className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {isAr ? 'كلمة المرور' : 'Password'}
                </label>
                <div className="relative">
                  <Lock
                    className="pointer-events-none absolute top-1/2 start-3.5 h-4 w-4 -translate-y-1/2"
                    style={{ color: 'var(--text-secondary)' }}
                    aria-hidden="true"
                  />
                  <input
                    id="login-password"
                    data-testid="login-password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="current-password"
                    placeholder={isAr ? 'أدخل كلمة المرور' : 'Enter your password'}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="tm-auth-input h-10 w-full rounded-[10px] ps-10 pe-10 text-sm outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="absolute top-1/2 end-3 -translate-y-1/2 rounded p-1 cursor-pointer hover:text-white"
                    style={{ color: 'var(--text-secondary)' }}
                  >
                    {showPassword ? (
                      <EyeOff className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <Eye className="h-4 w-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>

              <div className="flex items-center justify-between gap-2 text-xs">
                <label htmlFor="login-remember" className="inline-flex items-center gap-2 cursor-pointer" style={{ color: 'var(--text-secondary)' }}>
                  <input
                    id="login-remember"
                    type="checkbox"
                    checked={rememberMe}
                    onChange={(e) => setRememberMe(e.target.checked)}
                    className="h-3.5 w-3.5 rounded accent-[#e11d3b] cursor-pointer"
                  />
                  <span>{isAr ? 'تذكرني' : 'Remember me'}</span>
                </label>

                <button
                  type="button"
                  onClick={() => setRecoveryOpen(true)}
                  className="cursor-pointer font-medium hover:underline"
                  style={{ color: 'var(--brand-text)' }}
                >
                  {isAr ? 'نسيت كلمة المرور؟' : 'Forgot password?'}
                </button>
              </div>

              <button
                type="submit"
                disabled={loading}
                data-testid="login-submit-button"
                className="tm-auth-submit flex h-10 w-full items-center justify-center gap-2 rounded-[10px] text-sm font-semibold cursor-pointer disabled:opacity-60"
              >
                <span>
                  {loading
                    ? isLive
                      ? isAr
                        ? 'جارٍ التحقق عبر الخادم الحي...'
                        : 'Authenticating...'
                      : isAr
                        ? 'جارٍ فتح جلسة المعاينة...'
                        : 'Signing in (Demo)...'
                    : isAr
                      ? 'تسجيل الدخول'
                      : 'Sign In'}
                </span>
                <ArrowRight className="h-4 w-4 rtl:rotate-180" aria-hidden="true" />
              </button>
            </form>

            {/* Divider */}
            <div className="flex items-center gap-3 py-0.5">
              <span className="h-px flex-1 bg-white/12" aria-hidden="true" />
              <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                {isAr ? 'أو المتابعة عبر' : 'or continue with'}
              </span>
              <span className="h-px flex-1 bg-white/12" aria-hidden="true" />
            </div>

            {/* Explicitly Unavailable Enterprise OAuth Controls (zero fake OAuth fabrication) */}
            <div className="space-y-2">
              <button
                type="button"
                disabled
                title={
                  isAr
                    ? 'تسجيل الدخول الموحّد عبر Microsoft غير متاح في وضع المعاينة المعزول.'
                    : 'Microsoft SSO is unavailable in isolated demo preview mode (pending Backend API freeze).'
                }
                data-testid="login-sso-microsoft-unavailable"
                className="tm-auth-sso flex h-10 w-full items-center justify-center gap-2.5 rounded-[10px] px-4 text-xs font-medium opacity-70 cursor-not-allowed"
                style={{ color: 'var(--text-primary)' }}
              >
                <MicrosoftIcon />
                <span>{isAr ? 'المتابعة عبر Microsoft (غير متاح)' : 'Continue with Microsoft'}</span>
                <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
                  ({isAr ? 'قريبًا' : 'Unavailable'})
                </span>
              </button>

              <button
                type="button"
                disabled
                title={
                  isAr
                    ? 'تسجيل الدخول الموحّد عبر Google غير متاح في وضع المعاينة المعزول.'
                    : 'Google SSO is unavailable in isolated demo preview mode (pending Backend API freeze).'
                }
                data-testid="login-sso-google-unavailable"
                className="tm-auth-sso flex h-10 w-full items-center justify-center gap-2.5 rounded-[10px] px-4 text-xs font-medium opacity-70 cursor-not-allowed"
                style={{ color: 'var(--text-primary)' }}
              >
                <GoogleIcon />
                <span>{isAr ? 'المتابعة عبر Google (غير متاح)' : 'Continue with Google'}</span>
                <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
                  ({isAr ? 'قريبًا' : 'Unavailable'})
                </span>
              </button>
            </div>

            <div className="space-y-1.5 pt-0.5 text-center">
              <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                {isAr ? 'ليس لديك حساب؟' : "Don't have an account?"}{' '}
                <Link
                  to="/#contact"
                  className="font-medium underline underline-offset-4 hover:brightness-110"
                  style={{ color: 'var(--brand-text)' }}
                >
                  {isAr ? 'طلب صلاحية وصول' : 'Request access'}
                </Link>
              </p>

              <p className="text-[10.5px] leading-snug" style={{ color: 'var(--text-secondary)' }}>
                {isAr
                  ? 'معاينة مصادقة معزولة فقط — ليست أمان إنتاجي؛ MFA وSSO يتفعّلان بعد تجميد الـ Backend.'
                  : 'Isolated demo auth preview — production SSO & fail-closed MFA activate after Backend API freeze.'}
              </p>
            </div>
          </div>
        </section>
      </div>

      <Dialog
        open={recoveryOpen}
        onOpenChange={setRecoveryOpen}
        title={isAr ? 'استعادة الحساب والتحقق متعدد العوامل (MFA)' : 'Account Recovery & MFA Availability'}
        description={
          isAr
            ? 'حالة التكامل الخلفي الفعلية وفق مصفوفة العقد الأولي.'
            : 'Actual backend availability status per provisional contract handover.'
        }
      >
        <div className="space-y-3 text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          <p>
            {isAr
              ? 'استعادة كلمة المرور الذاتية وMicrosoft/Google SSO والتحقق متعدد العوامل (MFA) غير مفعّلة في وضع المعاينة الأمامية المعزول.'
              : 'Self-service password reset, Microsoft/Google SSO, and live MFA challenge verification are unavailable in isolated frontend demo mode.'}
          </p>
          <p style={{ color: 'var(--text-primary)' }}>
            {isAr
              ? 'في التكامل الإنتاجي المعتمد: يُرفض الدخول بكلمة المرور وحدها فور اشتراط MFA (مبدأ الفشل الآمن Fail-Closed).'
              : 'In authorized production integration: password-only sign-in fails closed whenever organization policy requires MFA.'}
          </p>
          <button
            type="button"
            onClick={() => {
              setSessionExpired((v) => !v);
              setRecoveryOpen(false);
            }}
            className="text-xs font-medium underline cursor-pointer"
            style={{ color: 'var(--brand-text)' }}
          >
            {isAr ? 'معاينة تنبيه انتهاء الجلسة' : 'Toggle session-expired preview banner'}
          </button>
        </div>
      </Dialog>
    </div>
  );
}
