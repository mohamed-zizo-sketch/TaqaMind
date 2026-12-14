import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { I18nextProvider } from 'react-i18next';
import i18n, { getInitialLocale, type SupportedLocale } from '@/i18n';

interface I18nContextValue {
  readonly locale: SupportedLocale;
  readonly direction: 'ltr' | 'rtl';
  readonly setLocale: (next: SupportedLocale) => void;
  readonly toggleLocale: () => void;
}

const STORAGE_KEY = 'taqamind.lang';
const I18nContext = createContext<I18nContextValue | null>(null);

export function I18nProvider({ children }: { readonly children: ReactNode }) {
  const [locale, setLocaleState] = useState<SupportedLocale>(() => getInitialLocale());
  const direction: 'ltr' | 'rtl' = locale === 'ar' ? 'rtl' : 'ltr';

  useEffect(() => {
    void i18n.changeLanguage(locale);
    document.documentElement.setAttribute('lang', locale);
    document.documentElement.setAttribute('dir', direction);
  }, [locale, direction]);

  const setLocale = useCallback((next: SupportedLocale) => {
    setLocaleState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Continue in-memory
    }
  }, []);

  const toggleLocale = useCallback(() => {
    setLocale(locale === 'en' ? 'ar' : 'en');
  }, [locale, setLocale]);

  const value = useMemo(
    () => ({ locale, direction, setLocale, toggleLocale }),
    [locale, direction, setLocale, toggleLocale],
  );

  return (
    <I18nextProvider i18n={i18n}>
      <I18nContext.Provider value={value}>{children}</I18nContext.Provider>
    </I18nextProvider>
  );
}

export function useLocale(): I18nContextValue {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error('useLocale must be used within I18nProvider');
  return ctx;
}
