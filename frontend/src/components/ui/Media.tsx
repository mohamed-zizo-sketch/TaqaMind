import { useCallback, useEffect, useRef, type ReactNode } from 'react';
import type { SectorId } from '@/contracts/viewModels';

export type PosterKind = SectorId | 'brand';

const POSTER_PATHS: Record<PosterKind, string> = {
  brand: '/media/posters/brand.webp',
  textile: '/media/posters/textile.webp',
  iron: '/media/posters/iron.webp',
  food_beverage: '/media/posters/food-beverage.webp',
};

export interface MediaPosterSlotProps {
  readonly kind: PosterKind;
  readonly alt: string;
  readonly children: ReactNode;
  readonly className?: string;
}

/**
 * High-contrast Liquid Glass industrial hero banner with localized text-side scrim
 * and signature diagonal crimson architectural sheen.
 */
export function MediaPosterSlot({
  kind,
  alt,
  children,
  className = '',
}: MediaPosterSlotProps) {
  return (
    <section className={`tm-hero-banner tm-luminous-frame ${className}`}>
      <img
        src={POSTER_PATHS[kind]}
        alt={alt}
        loading="eager"
        decoding="async"
        className="tm-hero-photo pointer-events-none absolute inset-0 h-full w-full object-cover object-center"
      />
      <div className="tm-hero-scrim" aria-hidden="true" />
      <div className="tm-hero-crimson-wash" aria-hidden="true" />
      <div className="relative z-10 p-5 sm:p-6">{children}</div>
    </section>
  );
}

export interface HoverVideoPreviewProps {
  readonly src: string;
  readonly poster: string;
  readonly active: boolean;
  readonly className?: string;
}

/**
 * Controlled hover/selected industry video preview using lossless audio-free stream:
 * - Only mounts and decodes when active === true so inactive cards decode ZERO frames.
 * - Sets defaultMuted + muted + playsInline synchronously via callback ref before media evaluation.
 */
export function HoverVideoPreview({
  src,
  poster,
  active,
  className = '',
}: HoverVideoPreviewProps) {
  const ref = useRef<HTMLVideoElement | null>(null);

  const attachNode = useCallback((node: HTMLVideoElement | null) => {
    ref.current = node;
    if (node) {
      node.defaultMuted = true;
      node.muted = true;
      node.playsInline = true;
      node.setAttribute('muted', '');
      node.setAttribute('playsinline', '');
    }
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el || !active) return;

    const start = () => {
      if (el.paused) {
        void el.play().catch(() => {});
      }
    };

    el.addEventListener('canplay', start);
    start();

    return () => {
      el.removeEventListener('canplay', start);
      el.pause();
    };
  }, [active, src]);

  if (!active) return null;

  return (
    <video
      ref={attachNode}
      src={src}
      poster={poster}
      muted
      loop
      playsInline
      preload="auto"
      aria-hidden="true"
      className={className}
    />
  );
}
