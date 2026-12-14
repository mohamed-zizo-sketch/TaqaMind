import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  Clock,
  Info,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react';
import type { ReactNode } from 'react';

export type BadgeTone = 'success' | 'warning' | 'info' | 'error' | 'neutral' | 'brand';

export interface StatusBadgeProps {
  readonly tone: BadgeTone;
  readonly label: string;
  readonly icon?: ReactNode;
  readonly className?: string;
}

const TONE_STYLES: Record<BadgeTone, React.CSSProperties> = {
  success: {
    color: 'var(--status-success)',
    backgroundColor: 'var(--status-success-bg)',
    borderColor: 'var(--status-success-border)',
  },
  warning: {
    color: 'var(--status-warning)',
    backgroundColor: 'var(--status-warning-bg)',
    borderColor: 'var(--status-warning-border)',
  },
  info: {
    color: 'var(--status-info)',
    backgroundColor: 'var(--status-info-bg)',
    borderColor: 'var(--status-info-border)',
  },
  error: {
    color: 'var(--status-error)',
    backgroundColor: 'var(--status-error-bg)',
    borderColor: 'var(--status-error-border)',
  },
  brand: {
    color: 'var(--brand-text)',
    backgroundColor: 'var(--brand-tint)',
    borderColor: 'var(--brand-border)',
  },
  neutral: {
    color: 'var(--text-secondary)',
    backgroundColor: 'var(--surface-elevated)',
    borderColor: 'var(--border)',
  },
};

function defaultIconForTone(tone: BadgeTone): ReactNode {
  switch (tone) {
    case 'success':
      return <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    case 'warning':
      return <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    case 'info':
      return <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    case 'error':
      return <XCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    case 'brand':
      return <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
    case 'neutral':
      return <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />;
  }
}

/**
 * Accessible status indicator: always renders an icon + text label, never color alone.
 */
export function StatusBadge({ tone, label, icon, className = '' }: StatusBadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-[var(--radius-pill)] border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap ${className}`}
      style={TONE_STYLES[tone]}
    >
      {icon ?? defaultIconForTone(tone)}
      <span>{label}</span>
    </span>
  );
}

export function AbstentionBadge({ label }: { readonly label: string }) {
  return (
    <StatusBadge
      tone="warning"
      label={label}
      icon={<Ban className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
    />
  );
}

export function UnavailableBadge({ label }: { readonly label: string }) {
  return (
    <StatusBadge
      tone="error"
      label={label}
      icon={<ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />}
    />
  );
}
