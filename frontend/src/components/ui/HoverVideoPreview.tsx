import { useCallback, useEffect, useRef } from 'react';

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
