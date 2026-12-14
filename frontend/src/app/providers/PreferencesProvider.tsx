import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';

export type VideoQualityPref = 'auto' | '720p_web';

export interface PreferencesContextValue {
  readonly showCinematicIntros: boolean;
  readonly videoAutoplayMuted: boolean;
  readonly videoQuality: VideoQualityPref;
  readonly compactDensity: boolean;
  readonly demoSignedIn: boolean;
  readonly demoUserEmail: string;
  readonly setShowCinematicIntros: (next: boolean) => void;
  readonly setVideoAutoplayMuted: (next: boolean) => void;
  readonly setVideoQuality: (next: VideoQualityPref) => void;
  readonly setCompactDensity: (next: boolean) => void;
  readonly signInDemo: (email: string) => void;
  readonly signOutDemo: () => void;
}

const STORAGE_PREFIX = 'taqamind.pref.';
const PreferencesContext = createContext<PreferencesContextValue | null>(null);

function readBool(key: string, fallback: boolean): boolean {
  try {
    const raw = window.localStorage.getItem(STORAGE_PREFIX + key);
    if (raw === 'true') return true;
    if (raw === 'false') return false;
  } catch {
    // ignore storage restriction
  }
  return fallback;
}

function writeBool(key: string, value: boolean): void {
  try {
    window.localStorage.setItem(STORAGE_PREFIX + key, value ? 'true' : 'false');
  } catch {
    // ignore
  }
}

export function PreferencesProvider({ children }: { readonly children: ReactNode }) {
  const [showCinematicIntros, setShowCinematicIntrosState] = useState<boolean>(() =>
    readBool('showCinematicIntros', true),
  );
  const [videoAutoplayMuted, setVideoAutoplayMutedState] = useState<boolean>(() =>
    readBool('videoAutoplayMuted', true),
  );
  const [videoQuality, setVideoQualityState] = useState<VideoQualityPref>('auto');
  const [compactDensity, setCompactDensityState] = useState<boolean>(() =>
    readBool('compactDensity', false),
  );
  const [demoSignedIn, setDemoSignedIn] = useState<boolean>(() =>
    readBool('demoSignedIn', true),
  );
  const [demoUserEmail, setDemoUserEmail] = useState<string>('demo.user@taqamind.ai');

  const setShowCinematicIntros = useCallback((next: boolean) => {
    setShowCinematicIntrosState(next);
    writeBool('showCinematicIntros', next);
  }, []);

  const setVideoAutoplayMuted = useCallback((next: boolean) => {
    setVideoAutoplayMutedState(next);
    writeBool('videoAutoplayMuted', next);
  }, []);

  const setVideoQuality = useCallback((next: VideoQualityPref) => {
    setVideoQualityState(next);
  }, []);

  const setCompactDensity = useCallback((next: boolean) => {
    setCompactDensityState(next);
    writeBool('compactDensity', next);
  }, []);

  const signInDemo = useCallback((email: string) => {
    setDemoUserEmail(email.trim() || 'demo.user@taqamind.ai');
    setDemoSignedIn(true);
    writeBool('demoSignedIn', true);
  }, []);

  const signOutDemo = useCallback(() => {
    setDemoSignedIn(false);
    writeBool('demoSignedIn', false);
  }, []);

  const value = useMemo(
    () => ({
      showCinematicIntros,
      videoAutoplayMuted,
      videoQuality,
      compactDensity,
      demoSignedIn,
      demoUserEmail,
      setShowCinematicIntros,
      setVideoAutoplayMuted,
      setVideoQuality,
      setCompactDensity,
      signInDemo,
      signOutDemo,
    }),
    [
      showCinematicIntros,
      videoAutoplayMuted,
      videoQuality,
      compactDensity,
      demoSignedIn,
      demoUserEmail,
      setShowCinematicIntros,
      setVideoAutoplayMuted,
      setVideoQuality,
      setCompactDensity,
      signInDemo,
      signOutDemo,
    ],
  );

  return <PreferencesContext.Provider value={value}>{children}</PreferencesContext.Provider>;
}

export function usePreferences(): PreferencesContextValue {
  const ctx = useContext(PreferencesContext);
  if (!ctx) throw new Error('usePreferences must be used within PreferencesProvider');
  return ctx;
}
