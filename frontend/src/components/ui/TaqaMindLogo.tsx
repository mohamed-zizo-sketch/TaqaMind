import { useTranslation } from 'react-i18next';

export interface TaqaMindLogoProps {
  readonly compact?: boolean;
  readonly showSubtitle?: boolean;
  readonly className?: string;
}

/**
 * Faithful inline SVG vector mark matching logo-high-resolution-reference.jpg:
 * Segmented architectural crimson hexagon (#E11D3B) framing the sharp diagonal lightning bolt.
 */
export function TaqaMindLogo({
  compact = false,
  showSubtitle = true,
  className = '',
}: TaqaMindLogoProps) {
  const { t } = useTranslation();

  return (
    <span
      dir="ltr"
      className={`inline-flex items-center gap-2.5 select-none ${className}`}
      aria-label={t('brand.name')}
    >
      <svg
        width="36"
        height="36"
        viewBox="0 0 64 64"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
        className="shrink-0"
      >
        <path d="M29.4 6.5L10 17.7V40.8L15.4 37.7V20.8L29.4 12.7V6.5Z" fill="#E11D3B" />
        <path d="M11.6 45.2L29.4 55.5V49.3L17 42.1L11.6 45.2Z" fill="#E11D3B" />
        <path d="M34.6 6.5V12.7L48.6 20.8V37.7L54 40.8V17.7L34.6 6.5Z" fill="#E11D3B" />
        <path d="M52.4 45.2L47 42.1L34.6 49.3V55.5L52.4 45.2Z" fill="#E11D3B" />
        <path d="M37.2 13.5L21 35.6H30.2L26.8 50.8L43.2 28.4H33.8L37.2 13.5Z" fill="#E11D3B" />
      </svg>

      {!compact && (
        <span className="flex flex-col leading-none">
          <span className="text-[1.16rem] font-bold tracking-[-0.025em]">
            <span style={{ color: 'var(--text-primary)' }}>Taqa</span>
            <span style={{ color: 'var(--brand-text)' }}>Mind</span>
          </span>
          {showSubtitle && (
            <span
              className="mt-1 hidden sm:block text-[0.56rem] font-semibold tracking-[0.17em] uppercase"
              style={{ color: 'var(--text-secondary)' }}
            >
              {t('brand.subtitle')}
            </span>
          )}
        </span>
      )}
    </span>
  );
}
