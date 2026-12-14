import {
  Maximize,
  Maximize2,
  Minimize,
  Pause,
  Play,
  RotateCcw,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useLocale } from '@/app/providers/I18nProvider';
import { useMotion } from '@/app/providers/MotionProvider';
import { usePreferences } from '@/app/providers/PreferencesProvider';
import { BidiValue } from '@/components/ui/DataDisplay';

export interface CinematicVideoPlayerProps {
  /** Original master video with full audio — always used inside the expanded fullscreen viewer */
  readonly src: string;
  /** Optional lossless audio-free derivative for embedded background playback (bypasses audio-track autoplay blocks in Edge/Firefox/Chrome) */
  readonly backgroundSrc?: string;
  readonly poster: string;
  readonly title: string;
  readonly autoPlay?: boolean;
  readonly loop?: boolean;
  readonly className?: string;
  readonly children?: ReactNode;
  readonly testId?: string;
  /** Optional external control so a hero CTA ("Watch Full Video") can open the same clean viewer */
  readonly viewerOpen?: boolean;
  readonly onViewerOpenChange?: (open: boolean) => void;
  /** Optional placement override for the lower-corner fullscreen expand icon */
  readonly expandButtonClassName?: string;
}

function formatClock(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return '0:00';
  const mins = Math.floor(sec / 60);
  const rem = Math.floor(sec % 60);
  return `${mins}:${rem.toString().padStart(2, '0')}`;
}

/**
 * Production-grade embedded cinematic video player + dedicated full-frame viewer:
 * - Uses lossless audio-free background derivative (`backgroundSrc`) for embedded playback so Edge "Limit",
 *   Firefox "Block Audio", and Chrome strict autoplay policies allow immediate silent inline playback.
 * - Sets DOM `defaultMuted`, `muted`, `playsInline`, and HTML attributes synchronously in a callback ref
 *   before browser media evaluation, preventing the React `<video muted>` attribute omission race.
 * - Retries safely on loadedmetadata/loadeddata/canplay/stalled/ended; survives StrictMode & rerenders without restarting.
 * - Uses IntersectionObserver + Page Visibility API to pause offscreen decoding and resume at preserved position.
 * - Displays ONLY a sleek Liquid Glass fullscreen expand icon (plus minimal play fallback ONLY if autoplay is explicitly blocked,
 *   and an unobtrusive keyboard-focusable pause/resume button + global motion toggle).
 * - Expanded `<dialog showModal()>` displays the complete original master video with audio (`object-fit: contain`),
 *   zero website overlays, full controls inside viewer only, prevents duplicate playback, and restores position on close.
 */
export function CinematicVideoPlayer({
  src,
  backgroundSrc,
  poster,
  title,
  autoPlay = true,
  loop = true,
  className = '',
  children,
  testId = 'cinematic-video-player',
  viewerOpen: controlledViewerOpen,
  onViewerOpenChange,
  expandButtonClassName = 'bottom-5 end-5',
}: CinematicVideoPlayerProps) {
  const { direction, locale } = useLocale();
  const { reducedMotion } = useMotion();
  const { videoAutoplayMuted } = usePreferences();

  const containerRef = useRef<HTMLDivElement | null>(null);
  const embeddedVideoRef = useRef<HTMLVideoElement | null>(null);
  const viewerDialogRef = useRef<HTMLDialogElement | null>(null);
  const viewerStageRef = useRef<HTMLDivElement | null>(null);
  const viewerVideoRef = useRef<HTMLVideoElement | null>(null);
  const expandBtnRef = useRef<HTMLButtonElement | null>(null);
  const lastTriggerRef = useRef<HTMLElement | null>(null);
  const wasViewerOpenRef = useRef(false);
  const savedViewerTimeRef = useRef<number | null>(null);

  const [useFallbackMaster, setUseFallbackMaster] = useState(false);
  const [mediaError, setMediaError] = useState(false);
  const [autoplayBlocked, setAutoplayBlocked] = useState(false);
  const [userPausedEmbedded, setUserPausedEmbedded] = useState(false);
  const [isInViewport, setIsInViewport] = useState(true);
  const [isPageVisible, setIsPageVisible] = useState(
    () => (typeof document === 'undefined' ? true : document.visibilityState === 'visible'),
  );

  const [internalViewerOpen, setInternalViewerOpen] = useState(false);
  const viewerOpen = controlledViewerOpen ?? internalViewerOpen;
  const setViewerOpen = useCallback(
    (next: boolean) => {
      if (onViewerOpenChange) {
        onViewerOpenChange(next);
      } else {
        setInternalViewerOpen(next);
      }
    },
    [onViewerOpenChange],
  );

  const [viewerPlaying, setViewerPlaying] = useState(false);
  const [viewerMuted, setViewerMuted] = useState(false);
  const [viewerCurrentTime, setViewerCurrentTime] = useState(0);
  const [viewerDuration, setViewerDuration] = useState(0);
  const [isNativeFullscreen, setIsNativeFullscreen] = useState(false);

  const viewerTitleId = useId();
  const isAr = locale === 'ar';

  const embeddedSrc = !useFallbackMaster && backgroundSrc ? backgroundSrc : src;
  const prevEmbeddedSrcRef = useRef<string>(embeddedSrc);

  const shouldPlayEmbedded =
    autoPlay &&
    videoAutoplayMuted &&
    !reducedMotion &&
    !viewerOpen &&
    !userPausedEmbedded &&
    isInViewport &&
    isPageVisible;

  const shouldPlayEmbeddedRef = useRef(shouldPlayEmbedded);
  shouldPlayEmbeddedRef.current = shouldPlayEmbedded;

  // Synchronous callback ref: sets muted attributes at DOM attachment time before browser autoplay check
  const attachEmbeddedVideo = useCallback((node: HTMLVideoElement | null) => {
    embeddedVideoRef.current = node;
    if (node) {
      node.defaultMuted = true;
      node.muted = true;
      node.playsInline = true;
      node.setAttribute('muted', '');
      node.setAttribute('playsinline', '');
    }
  }, []);

  const attemptEmbeddedPlay = useCallback(() => {
    const el = embeddedVideoRef.current;
    if (!el || !shouldPlayEmbeddedRef.current) return;

    el.defaultMuted = true;
    el.muted = true;
    el.playsInline = true;
    el.setAttribute('muted', '');
    el.setAttribute('playsinline', '');

    if (!el.paused && !el.ended) {
      setAutoplayBlocked(false);
      return;
    }

    const promise = el.play();
    if (promise && typeof promise.then === 'function') {
      promise
        .then(() => {
          setAutoplayBlocked(false);
        })
        .catch((err: unknown) => {
          const name = err instanceof Error ? err.name : '';
          if (name === 'NotAllowedError') {
            setAutoplayBlocked(true);
            const unlock = () => {
              window.removeEventListener('pointerdown', unlock);
              window.removeEventListener('keydown', unlock);
              if (shouldPlayEmbeddedRef.current) {
                void el
                  .play()
                  .then(() => setAutoplayBlocked(false))
                  .catch(() => {});
              }
            };
            window.addEventListener('pointerdown', unlock, { once: true, passive: true });
            window.addEventListener('keydown', unlock, { once: true, passive: true });
          }
          // AbortError / transient load races retry cleanly on loadeddata/canplay
        });
    }
  }, []);

  // Reset source fallback state when props change
  useEffect(() => {
    setUseFallbackMaster(false);
    setMediaError(false);
  }, [src, backgroundSrc]);

  // Track viewport visibility via IntersectionObserver (pause offscreen decoding, resume on return)
  useEffect(() => {
    const node = containerRef.current;
    if (!node || typeof IntersectionObserver === 'undefined') return;

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry) {
          setIsInViewport(entry.isIntersecting);
        }
      },
      { threshold: 0.1 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  // Track browser tab visibility via Page Visibility API
  useEffect(() => {
    if (typeof document === 'undefined') return;
    const handleVisibility = () => {
      setIsPageVisible(document.visibilityState === 'visible');
    };
    document.addEventListener('visibilitychange', handleVisibility);
    return () => document.removeEventListener('visibilitychange', handleVisibility);
  }, []);

  // Reload cleanly when embeddedSrc actually changes (e.g., switching Sector Intro routes)
  useEffect(() => {
    const el = embeddedVideoRef.current;
    if (!el) return;
    if (prevEmbeddedSrcRef.current !== embeddedSrc) {
      prevEmbeddedSrcRef.current = embeddedSrc;
      el.defaultMuted = true;
      el.muted = true;
      el.load();
      if (shouldPlayEmbeddedRef.current) {
        attemptEmbeddedPlay();
      }
    }
  }, [embeddedSrc, attemptEmbeddedPlay]);

  // Manage embedded video play/pause lifecycle and resilient media recovery listeners
  useEffect(() => {
    const el = embeddedVideoRef.current;
    if (!el) return;

    el.defaultMuted = true;
    el.muted = true;
    el.playsInline = true;
    el.setAttribute('muted', '');
    el.setAttribute('playsinline', '');

    const onReadyOrRecover = () => {
      if (shouldPlayEmbeddedRef.current && (el.paused || el.ended)) {
        attemptEmbeddedPlay();
      }
    };

    const onPlaying = () => {
      setAutoplayBlocked(false);
    };

    const onEnded = () => {
      if (loop && shouldPlayEmbeddedRef.current) {
        el.currentTime = 0;
        attemptEmbeddedPlay();
      }
    };

    el.addEventListener('loadedmetadata', onReadyOrRecover);
    el.addEventListener('loadeddata', onReadyOrRecover);
    el.addEventListener('canplay', onReadyOrRecover);
    el.addEventListener('stalled', onReadyOrRecover);
    el.addEventListener('playing', onPlaying);
    el.addEventListener('ended', onEnded);

    if (shouldPlayEmbedded) {
      attemptEmbeddedPlay();
    } else {
      el.pause();
    }

    return () => {
      el.removeEventListener('loadedmetadata', onReadyOrRecover);
      el.removeEventListener('loadeddata', onReadyOrRecover);
      el.removeEventListener('canplay', onReadyOrRecover);
      el.removeEventListener('stalled', onReadyOrRecover);
      el.removeEventListener('playing', onPlaying);
      el.removeEventListener('ended', onEnded);
    };
  }, [shouldPlayEmbedded, loop, attemptEmbeddedPlay]);

  // Open/close native <dialog> cinematic viewer, prevent duplicate playback, sync position, and restore focus
  useEffect(() => {
    const dialog = viewerDialogRef.current;
    const viewerVideo = viewerVideoRef.current;
    const embeddedVideo = embeddedVideoRef.current;
    if (!dialog) return;

    if (viewerOpen) {
      wasViewerOpenRef.current = true;
      if (document.activeElement instanceof HTMLElement) {
        lastTriggerRef.current = document.activeElement;
      }

      const startTime = embeddedVideo?.currentTime || 0;
      if (embeddedVideo) {
        embeddedVideo.pause();
      }

      if (!dialog.open) {
        if (typeof dialog.showModal === 'function') {
          dialog.showModal();
        } else {
          dialog.setAttribute('open', '');
        }
      }

      if (viewerVideo) {
        const startViewerPlayback = () => {
          if (Number.isFinite(startTime) && startTime > 0 && viewerVideo.duration > startTime) {
            viewerVideo.currentTime = startTime;
          }
          viewerVideo.muted = false;
          setViewerMuted(false);
          const attempt = viewerVideo.play();
          if (attempt && typeof attempt.catch === 'function') {
            attempt.catch(() => {
              viewerVideo.muted = true;
              setViewerMuted(true);
              void viewerVideo.play().catch(() => setViewerPlaying(false));
            });
          }
        };

        if (viewerVideo.readyState >= 1) {
          startViewerPlayback();
        } else {
          viewerVideo.addEventListener('loadedmetadata', startViewerPlayback, { once: true });
        }
      }
    } else if (wasViewerOpenRef.current) {
      wasViewerOpenRef.current = false;

      if (viewerVideo) {
        if (Number.isFinite(viewerVideo.currentTime) && viewerVideo.currentTime > 0) {
          savedViewerTimeRef.current = viewerVideo.currentTime;
        }
        viewerVideo.pause();
      }

      if (document.fullscreenElement && typeof document.exitFullscreen === 'function') {
        void document.exitFullscreen().catch(() => {});
      }

      if (dialog.open) {
        if (typeof dialog.close === 'function') {
          dialog.close();
        } else {
          dialog.removeAttribute('open');
        }
        dialog.returnValue = '';
      }

      if (embeddedVideo && savedViewerTimeRef.current !== null) {
        const synced = savedViewerTimeRef.current;
        savedViewerTimeRef.current = null;
        if (Number.isFinite(synced) && (!embeddedVideo.duration || synced < embeddedVideo.duration)) {
          embeddedVideo.currentTime = synced;
        }
      }

      if (shouldPlayEmbeddedRef.current) {
        attemptEmbeddedPlay();
      }

      const target = lastTriggerRef.current ?? expandBtnRef.current;
      if (target && typeof target.focus === 'function') {
        target.focus();
      }
    }
  }, [viewerOpen, attemptEmbeddedPlay]);

  // Sync native <dialog> Escape / close event and fullscreenchange
  useEffect(() => {
    const dialog = viewerDialogRef.current;
    if (!dialog) return;

    const handleClose = () => {
      dialog.returnValue = '';
      setViewerOpen(false);
    };

    const handleFsChange = () => {
      setIsNativeFullscreen(Boolean(document.fullscreenElement));
    };

    dialog.addEventListener('close', handleClose);
    document.addEventListener('fullscreenchange', handleFsChange);
    return () => {
      dialog.removeEventListener('close', handleClose);
      document.removeEventListener('fullscreenchange', handleFsChange);
    };
  }, [setViewerOpen]);

  const handleEmbeddedError = () => {
    if (!useFallbackMaster && backgroundSrc) {
      setUseFallbackMaster(true);
    } else {
      setMediaError(true);
    }
  };

  const handleManualFallbackPlay = () => {
    setUserPausedEmbedded(false);
    const el = embeddedVideoRef.current;
    if (!el) return;
    el.defaultMuted = true;
    el.muted = true;
    void el
      .play()
      .then(() => setAutoplayBlocked(false))
      .catch(() => {});
  };

  const toggleViewerPlay = () => {
    const el = viewerVideoRef.current;
    if (!el) return;
    if (el.paused) {
      void el.play().catch(() => setViewerPlaying(false));
    } else {
      el.pause();
    }
  };

  const toggleViewerMute = () => {
    const el = viewerVideoRef.current;
    if (!el) return;
    el.muted = !el.muted;
    setViewerMuted(el.muted);
  };

  const handleViewerReplay = () => {
    const el = viewerVideoRef.current;
    if (!el) return;
    el.currentTime = 0;
    void el.play().catch(() => setViewerPlaying(false));
  };

  const handleViewerSeek = (nextSec: number) => {
    const el = viewerVideoRef.current;
    if (!el || !Number.isFinite(nextSec)) return;
    el.currentTime = nextSec;
    setViewerCurrentTime(nextSec);
  };

  const toggleNativeFullscreen = () => {
    const stage = viewerStageRef.current;
    if (!stage) return;
    if (!document.fullscreenElement && typeof stage.requestFullscreen === 'function') {
      void stage.requestFullscreen().catch(() => {});
    } else if (document.fullscreenElement && typeof document.exitFullscreen === 'function') {
      void document.exitFullscreen().catch(() => {});
    }
  };

  const progressPct =
    viewerDuration > 0 ? Math.min(100, (viewerCurrentTime / viewerDuration) * 100) : 0;

  const localizedScrim =
    direction === 'rtl'
      ? 'linear-gradient(270deg, rgba(7,9,13,0.84) 0%, rgba(7,9,13,0.50) 32%, rgba(7,9,13,0.10) 58%, transparent 82%)'
      : 'linear-gradient(90deg, rgba(7,9,13,0.84) 0%, rgba(7,9,13,0.50) 32%, rgba(7,9,13,0.10) 58%, transparent 82%)';

  return (
    <div
      ref={containerRef}
      data-testid={testId}
      className={`relative overflow-hidden bg-[#07090d] ${className}`}
    >
      {/* Radiant Audio-Free Embedded Background Video */}
      {!mediaError ? (
        <video
          ref={attachEmbeddedVideo}
          src={embeddedSrc}
          poster={poster}
          muted
          loop={loop}
          playsInline
          preload="auto"
          aria-label={title}
          onError={handleEmbeddedError}
          className="absolute inset-0 h-full w-full object-cover object-center brightness-[1.10] contrast-[1.09] saturate-[1.14]"
        >
          <track kind="captions" label="Ambient industrial sequence" />
        </video>
      ) : (
        <img
          src={poster}
          alt={title}
          className="absolute inset-0 h-full w-full object-cover object-center brightness-[1.10] contrast-[1.09] saturate-[1.12]"
        />
      )}

      {/* Localized gradient strictly behind foreground typography */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{ background: localizedScrim }}
      />
      {/* Bottom blend into Obsidian canvas */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 bottom-0 h-24"
        style={{
          background: 'linear-gradient(180deg, transparent 0%, rgba(10,12,16,0.94) 100%)',
        }}
      />
      {/* Luminous Crimson Specular Lighting Layer (presentation-only, preserves master video) */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            'radial-gradient(ellipse 48% 52% at 84% 38%, rgba(225,29,59,0.22) 0%, transparent 66%), radial-gradient(ellipse 36% 40% at 62% 16%, rgba(255,59,92,0.14) 0%, transparent 64%), radial-gradient(ellipse 34% 36% at 14% 80%, rgba(225,29,59,0.14) 0%, transparent 72%)',
        }}
      />

      {/* Foreground Page Composition */}
      <div className="relative z-10 flex h-full w-full flex-col justify-center">{children}</div>

      {/* Keyboard-accessible unobtrusive pause/resume control (revealed on focus, zero visual clutter) */}
      <button
        type="button"
        onClick={() => setUserPausedEmbedded((prev) => !prev)}
        data-testid={`${testId}-a11y-pause`}
        aria-pressed={userPausedEmbedded}
        className="sr-only focus:not-sr-only focus:absolute focus:top-4 focus:end-4 focus:z-40 tm-glass-pill px-3 py-1.5 text-xs font-medium text-white cursor-pointer"
      >
        {userPausedEmbedded
          ? isAr
            ? 'تشغيل فيديو الخلفية'
            : 'Resume background video'
          : isAr
            ? 'إيقاف فيديو الخلفية مؤقتًا'
            : 'Pause background video'}
      </button>

      {/* Lower-corner controls: ONLY sleek Liquid Glass expand icon (+ minimal play fallback ONLY if autoplay explicitly blocked) */}
      <div className={`absolute ${expandButtonClassName} z-30 flex items-center gap-2`}>
        {autoplayBlocked && !userPausedEmbedded && !reducedMotion && (
          <button
            type="button"
            onClick={handleManualFallbackPlay}
            aria-label={isAr ? 'تشغيل فيديو الخلفية' : 'Play background video'}
            title={isAr ? 'تشغيل الفيديو' : 'Play background video'}
            data-testid={`${testId}-play-fallback`}
            className="tm-glass-control inline-flex h-10 w-10 items-center justify-center rounded-full text-white transition-all hover:scale-105 cursor-pointer"
          >
            <Play className="h-4 w-4 ms-0.5" aria-hidden="true" />
          </button>
        )}

        <button
          ref={expandBtnRef}
          type="button"
          onClick={() => setViewerOpen(true)}
          aria-label={isAr ? `توسيع الفيديو بملء الشاشة — ${title}` : `Expand video fullscreen — ${title}`}
          title={isAr ? 'مشاهدة الفيديو بالكامل' : 'Watch full video'}
          data-testid={`${testId}-expand`}
          className="tm-glass-control inline-flex h-10 w-10 items-center justify-center rounded-full text-white transition-all hover:scale-105 cursor-pointer"
        >
          <Maximize2 className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      {/* Dedicated Full-Frame Accessible Cinematic Viewer (<dialog showModal()>) — plays ORIGINAL master with audio */}
      <dialog
        ref={viewerDialogRef}
        aria-labelledby={viewerTitleId}
        className="tm-cinema-dialog"
        data-testid={`${testId}-viewer`}
      >
        <div ref={viewerStageRef} className="flex h-full w-full flex-col bg-[#050608]">
          <div className="tm-glass-bar flex items-center justify-between gap-3 border-b border-white/12 px-4 py-3 sm:px-6">
            <h2 id={viewerTitleId} className="truncate text-sm font-semibold text-white">
              {title}
            </h2>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={toggleNativeFullscreen}
                aria-label={isNativeFullscreen ? 'Exit browser fullscreen' : 'Enter browser fullscreen'}
                className="tm-glass-control inline-flex h-9 w-9 items-center justify-center rounded-[var(--radius-btn)] text-white cursor-pointer"
              >
                {isNativeFullscreen ? (
                  <Minimize className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Maximize className="h-4 w-4" aria-hidden="true" />
                )}
              </button>
              <button
                type="button"
                onClick={() => setViewerOpen(false)}
                aria-label={isAr ? 'إغلاق عارض الفيديو' : 'Close video viewer'}
                data-testid={`${testId}-viewer-close`}
                className="tm-glass-control inline-flex h-9 items-center gap-1.5 rounded-[var(--radius-btn)] px-3 text-xs font-medium text-white cursor-pointer"
              >
                <X className="h-4 w-4" aria-hidden="true" />
                <span>{isAr ? 'إغلاق' : 'Close'}</span>
              </button>
            </div>
          </div>

          {/* Uncropped, Unobstructed Full Master Video Frame (object-fit: contain, ZERO website overlays) */}
          <div className="relative flex flex-1 min-h-0 items-center justify-center bg-[#050608] p-2 sm:p-4">
            {viewerOpen && (
              <video
                ref={viewerVideoRef}
                src={src}
                poster={poster}
                muted={viewerMuted}
                playsInline
                preload="auto"
                onPlay={() => setViewerPlaying(true)}
                onPause={() => setViewerPlaying(false)}
                onLoadedMetadata={(e) => setViewerDuration(e.currentTarget.duration || 0)}
                onTimeUpdate={(e) => setViewerCurrentTime(e.currentTarget.currentTime || 0)}
                className="h-full w-full object-contain"
              >
                <track kind="captions" label="Industrial video sequence" />
              </video>
            )}
          </div>

          {/* Playback Controls Exclusively Inside Expanded Viewer */}
          <div className="tm-glass-bar flex flex-wrap items-center gap-3 border-t border-white/12 px-4 py-3 sm:px-6">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={toggleViewerPlay}
                aria-label={viewerPlaying ? 'Pause video' : 'Play video'}
                data-testid={`${testId}-viewer-play`}
                className="tm-glass-control inline-flex h-9 w-9 items-center justify-center rounded-full text-white cursor-pointer"
              >
                {viewerPlaying ? (
                  <Pause className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Play className="h-4 w-4 ms-0.5" aria-hidden="true" />
                )}
              </button>

              <button
                type="button"
                onClick={toggleViewerMute}
                aria-label={viewerMuted ? 'Unmute video' : 'Mute video'}
                className="tm-glass-control inline-flex h-9 w-9 items-center justify-center rounded-full text-white cursor-pointer"
              >
                {viewerMuted ? (
                  <VolumeX className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Volume2 className="h-4 w-4" aria-hidden="true" />
                )}
              </button>

              <button
                type="button"
                onClick={handleViewerReplay}
                aria-label="Replay video"
                className="tm-glass-control inline-flex h-9 w-9 items-center justify-center rounded-full text-white cursor-pointer"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            <span className="text-xs text-white/85 whitespace-nowrap">
              <BidiValue mono>
                {formatClock(viewerCurrentTime)} / {formatClock(viewerDuration)}
              </BidiValue>
            </span>

            <div dir="ltr" className="flex flex-1 items-center min-w-[140px]">
              <input
                type="range"
                min={0}
                max={viewerDuration || 100}
                step={0.1}
                value={viewerCurrentTime}
                aria-label="Video playback progress"
                onChange={(e) => handleViewerSeek(Number(e.target.value))}
                className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-white/20 accent-[#e11d3b]"
                style={{
                  background: `linear-gradient(90deg, #e11d3b ${progressPct}%, rgba(255,255,255,0.22) ${progressPct}%)`,
                }}
              />
            </div>
          </div>
        </div>
      </dialog>
    </div>
  );
}
