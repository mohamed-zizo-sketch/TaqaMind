import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import ar from '@/i18n/locales/ar.json';
import en from '@/i18n/locales/en.json';

export type SupportedLocale = 'en' | 'ar';

export function getInitialLocale(): SupportedLocale {
  try {
    const saved = window.localStorage.getItem('taqamind.lang');
    if (saved === 'ar' || saved === 'en') {
      return saved;
    }
  } catch {
    // Ignore restricted storage
  }
  return 'en';
}

if (!i18n.isInitialized) {
  void i18n.use(initReactI18next).init({
    resources: {
      en: { translation: en },
      ar: { translation: ar },
    },
    lng: typeof window !== 'undefined' ? getInitialLocale() : 'en',
    fallbackLng: 'en',
    interpolation: {
      escapeValue: false,
    },
  });
}

export default i18n;
