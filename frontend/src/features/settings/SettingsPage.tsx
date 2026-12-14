import {
  AlertTriangle,
  Film,
  Monitor,
  Server,
  SlidersHorizontal,
} from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { taqamindApi } from '@/api/client';
import { useLocale } from '@/app/providers/I18nProvider';
import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { useMotion, type MotionPreference } from '@/app/providers/MotionProvider';
import { usePreferences, type VideoQualityPref } from '@/app/providers/PreferencesProvider';
import { useTheme, type ThemePreference } from '@/app/providers/ThemeProvider';
import { Button } from '@/components/ui/FormControls';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/DataDisplay';
import { MediaPosterSlot } from '@/components/ui/Media';
import { Select } from '@/components/ui/Select';
import { StatusBadge } from '@/components/ui/StatusBadge';

function FaultInjector({ shouldThrow }: { readonly shouldThrow: boolean }) {
  if (shouldThrow) {
    throw new Error('Intentional FE-WP01 route boundary resilience check.');
  }
  return null;
}

export function SettingsPage() {
  const { t } = useTranslation();
  const { locale, setLocale } = useLocale();
  const { preference: themePref, setPreference: setThemePref } = useTheme();
  const { preference: motionPref, setPreference: setMotionPref } = useMotion();
  const {
    showCinematicIntros,
    videoAutoplayMuted,
    videoQuality,
    compactDensity,
    setShowCinematicIntros,
    setVideoAutoplayMuted,
    setVideoQuality,
    setCompactDensity,
  } = usePreferences();

  const { runtimeMode, setRuntimeMode, backendReachable, session } = useLiveApi();
  const [healthResult, setHealthResult] = useState<string | null>(null);
  const [triggerError, setTriggerError] = useState(false);
  const isAr = locale === 'ar';

  const handleCheckHealth = async () => {
    try {
      const [live, ready] = await Promise.all([taqamindApi.getLiveness(), taqamindApi.getReadiness()]);
      setHealthResult(`live=${live.status}, ready=${ready.status}`);
    } catch {
      setHealthResult('Backend /api/v1/health unreachable');
    }
  };

  return (
    <div className="space-y-5 tm-enter">
      <FaultInjector shouldThrow={triggerError} />

      <MediaPosterSlot kind="brand" alt={t('nav.settings')}>
        <div className="space-y-2">
          <StatusBadge
            tone={runtimeMode === 'live' ? 'info' : 'brand'}
            label={runtimeMode === 'live' ? (isAr?'متصل بالخادم':'Factory account') : t('common.demoData')}
          />
          <h1 className="text-2xl sm:text-3xl font-bold tracking-[-0.02em]" style={{ color: 'var(--text-primary)' }}>
            {isAr ? 'إعدادات النظام وتفضيلات الواجهة' : 'Settings & Interface Preferences'}
          </h1>
          <p className="text-xs sm:text-sm" style={{ color: 'var(--text-secondary)' }}>
            {t('settings.preferencesSubtitle')}
          </p>
        </div>
      </MediaPosterSlot>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>{isAr ? 'الاتصال وطريقة الاستخدام' : 'Connection and workspace'}</CardTitle>
            <CardDescription>
              {isAr
                ? 'حساب المصنع بيعرض بياناتك. وضع المعاينة بيستخدم أمثلة منفصلة.'
                : 'Your factory account uses saved data. Preview mode uses separate examples.'}
            </CardDescription>
          </div>
          <Server className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
        </CardHeader>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant={runtimeMode === 'live' ? 'primary' : 'secondary'}
              onClick={() => setRuntimeMode('live')}
              data-testid="settings-mode-live"
            >
              {isAr?'حساب المصنع':'Factory account'}
            </Button>
            <Button
              size="sm"
              variant={runtimeMode === 'demo' ? 'primary' : 'secondary'}
              onClick={() => setRuntimeMode('demo')}
              data-testid="settings-mode-demo"
            >
              {isAr?'معاينة بأمثلة':'Preview with examples'}
            </Button>
            <Button size="sm" variant="secondary" onClick={() => void handleCheckHealth()}>
              {isAr?'اختبار الاتصال':'Check connection'}
            </Button>
          </div>
          <div className="font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>
            {healthResult ??
              `reachable=${String(backendReachable)} · session=${session ? session.display_name : 'none'}`}
          </div>
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* Theme, Language & Motion */}
        <Card>
          <CardHeader>
            <div>
              <CardTitle>{t('settings.preferencesTitle')}</CardTitle>
              <CardDescription>{isAr ? 'المظهر واللغة والاتجاه وتفضيلات الحركة.' : 'Theme, bilingual RTL layout, and motion sensitivity.'}</CardDescription>
            </div>
            <SlidersHorizontal className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-1.5">
              <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                {t('common.theme.label')}
              </span>
              <div className="flex flex-wrap gap-2">
                {(['dark', 'light', 'system'] as readonly ThemePreference[]).map((opt) => (
                  <Button
                    key={opt}
                    size="sm"
                    variant={themePref === opt ? 'primary' : 'secondary'}
                    aria-pressed={themePref === opt}
                    onClick={() => setThemePref(opt)}
                  >
                    {t(`common.theme.${opt}`)}
                  </Button>
                ))}
              </div>
            </div>

            <div className="space-y-1.5">
              <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                {t('common.language.label')}
              </span>
              <div className="flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant={locale === 'en' ? 'primary' : 'secondary'}
                  aria-pressed={locale === 'en'}
                  onClick={() => setLocale('en')}
                >
                  English (LTR)
                </Button>
                <Button
                  size="sm"
                  variant={locale === 'ar' ? 'primary' : 'secondary'}
                  aria-pressed={locale === 'ar'}
                  onClick={() => setLocale('ar')}
                >
                  العربية (RTL)
                </Button>
              </div>
            </div>

            <div className="space-y-1.5">
              <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                {t('common.motion.label')}
              </span>
              <div className="flex flex-wrap gap-2">
                {(['system', 'full', 'reduced'] as readonly MotionPreference[]).map((opt) => (
                  <Button
                    key={opt}
                    size="sm"
                    variant={motionPref === opt ? 'primary' : 'secondary'}
                    aria-pressed={motionPref === opt}
                    onClick={() => setMotionPref(opt)}
                  >
                    {opt === 'system' ? t('common.theme.system') : t(`common.motion.${opt}`)}
                  </Button>
                ))}
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Video & Display Preferences */}
        <Card>
          <CardHeader>
            <div>
              <CardTitle>{isAr ? 'تفضيلات الفيديو والعرض' : 'Video & Display Preferences'}</CardTitle>
              <CardDescription>{isAr ? 'التحكم في المقدمات السينمائية وجودة الوسائط وكثافة العرض.' : 'Control cinematic sector intros, muted autoplay, and workspace density.'}</CardDescription>
            </div>
            <Film className="h-4 w-4" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
          </CardHeader>
          <CardContent className="space-y-4 text-xs">
            <div className="flex items-center justify-between gap-3 rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
              <label htmlFor="pref-cinematic-intros" className="cursor-pointer flex-1">
                <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>
                  {isAr ? 'إظهار المقدمات السينمائية للقطاعات' : 'Show cinematic sector introductions'}
                </div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  {isAr ? 'تشغيل فيديوهات القطاعات عند الانتقال من بوابة القطاعات.' : 'Present sector video intros when navigating from Industry Gateway.'}
                </div>
              </label>
              <input
                id="pref-cinematic-intros"
                type="checkbox"
                checked={showCinematicIntros}
                onChange={(e) => setShowCinematicIntros(e.target.checked)}
                className="h-4 w-4 accent-[#922c40] cursor-pointer"
              />
            </div>

            <div className="flex items-center justify-between gap-3 rounded-[var(--radius-btn)] border p-3" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
              <label htmlFor="pref-video-autoplay" className="cursor-pointer flex-1">
                <div className="font-semibold" style={{ color: 'var(--text-primary)' }}>
                  {isAr ? 'التشغيل التلقائي الصامت للفيديو الرئيسي' : 'Autoplay muted cinematic hero'}
                </div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  {isAr ? 'يتوقف تلقائيًا عند تفعيل خيار تقليل الحركة.' : 'Automatically paused whenever reduced-motion is enabled.'}
                </div>
              </label>
              <input
                id="pref-video-autoplay"
                type="checkbox"
                checked={videoAutoplayMuted}
                onChange={(e) => setVideoAutoplayMuted(e.target.checked)}
                className="h-4 w-4 accent-[#922c40] cursor-pointer"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <Monitor className="h-4 w-4" style={{ color: 'var(--text-secondary)' }} aria-hidden="true" />
                <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                  {isAr ? 'جودة الفيديو' : 'Video Delivery Profile'}
                </span>
              </div>
              <Select
                value={videoQuality}
                onValueChange={(v) => setVideoQuality(v as VideoQualityPref)}
                ariaLabel="Video quality"
                options={[
                  { value: 'auto', label: 'Auto (Recommended · 720p Web)' },
                  { value: '720p_web', label: '720p Web Master MP4' },
                ]}
              />
            </div>

            <label className="flex items-center justify-between gap-3 rounded-[var(--radius-btn)] border p-3 cursor-pointer" style={{ backgroundColor: 'var(--surface-subtle)', borderColor: 'var(--border)' }}>
              <span className="font-semibold" style={{ color: 'var(--text-primary)' }}>
                {isAr ? 'كثافة جداول مضغوطة' : 'Compact table density'}
              </span>
              <input
                type="checkbox"
                checked={compactDensity}
                onChange={(e) => setCompactDensity(e.target.checked)}
                className="h-4 w-4 accent-[#922c40]"
              />
            </label>
          </CardContent>
        </Card>
      </div>

      {/* Resilience Verification */}
      <Card>
        <CardHeader>
          <div>
            <CardTitle>{t('settings.errorTestTitle')}</CardTitle>
            <CardDescription>{t('settings.errorTestSubtitle')}</CardDescription>
          </div>
          <AlertTriangle className="h-4 w-4" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />
        </CardHeader>
        <CardContent className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs leading-relaxed max-w-2xl" style={{ color: 'var(--text-secondary)' }}>
            {t('errors.boundaryBody')}
          </p>
          <Button
            variant="outline-brand"
            size="sm"
            onClick={() => setTriggerError(true)}
            data-testid="trigger-route-error"
          >
            {t('placeholders.errorBoundaryTest')}
          </Button>
        </CardContent>
      </Card>
    </div>
  );
}
