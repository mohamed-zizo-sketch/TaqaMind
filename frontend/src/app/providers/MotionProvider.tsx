import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

export type MotionPreference = 'system' | 'full' | 'reduced';

interface MotionContextValue {
  readonly preference: MotionPreference;
  readonly reducedMotion: boolean;
  readonly setPreference: (next: MotionPreference) => void;
  readonly toggleReducedMotion: () => void;
}

const STORAGE_KEY = 'taqamind.motion';
const MotionContext = createContext<MotionContextValue | null>(null);

function readOsReduced(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function readStoredMotion(): MotionPreference {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === 'full' || raw === 'reduced' || raw === 'system') return raw;
  } catch {
    // ignore
  }
  return 'system';
}

export function MotionProvider({ children }: { readonly children: ReactNode }) {
  const [preference, setPreferenceState] = useState<MotionPreference>(() => readStoredMotion());
  const [osReduced, setOsReduced] = useState<boolean>(() => readOsReduced());

  const reducedMotion = preference === 'reduced' || (preference === 'system' && osReduced);

  useEffect(() => {
    document.documentElement.setAttribute('data-motion', reducedMotion ? 'reduced' : 'full');
  }, [reducedMotion]);

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = (e: MediaQueryListEvent) => setOsReduced(e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  const setPreference = useCallback((next: MotionPreference) => {
    setPreferenceState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // ignore
    }
  }, []);

  const toggleReducedMotion = useCallback(() => {
    setPreference(reducedMotion ? 'full' : 'reduced');
  }, [reducedMotion, setPreference]);

  const value = useMemo(
    () => ({ preference, reducedMotion, setPreference, toggleReducedMotion }),
    [preference, reducedMotion, setPreference, toggleReducedMotion],
  );

  return <MotionContext.Provider value={value}>{children}</MotionContext.Provider>;
}

export function useMotion(): MotionContextValue {
  const ctx = useContext(MotionContext);
  if (!ctx) throw new Error('useMotion must be used within MotionProvider');
  return ctx;
}
