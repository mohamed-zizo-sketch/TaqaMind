import {
  AlertOctagon,
  Ban,
  FolderOpen,
  Lock,
  ShieldAlert,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { BidiValue } from '@/components/ui/BidiValue';
import { Button } from '@/components/ui/Button';
import { Skeleton } from '@/components/ui/Skeleton';
import { StatusBadge } from '@/components/ui/StatusBadge';

export type SemanticStateKind =
  | 'loading'
  | 'empty'
  | 'error'
  | 'permission_denied'
  | 'unavailable'
  | 'abstention';

export interface StatePanelProps {
  readonly kind: SemanticStateKind;
  readonly title?: string;
  readonly description?: string;
  readonly actionLabel?: string;
  readonly onAction?: () => void;
  readonly metadata?: ReactNode;
}

export function StatePanel({
  kind,
  title,
  description,
  actionLabel,
  onAction,
  metadata,
}: StatePanelProps) {
  const { t } = useTranslation();

  if (kind === 'loading') {
    return (
      <div
        role="status"
        aria-live="polite"
        className="tm-card p-5 space-y-3"
      >
        <div className="flex items-center justify-between gap-3">
          <span className="text-sm font-semibold" style={{ color: 'var(--text-primary)' }}>
            {title ?? t('states.loadingTitle')}
          </span>
          <StatusBadge tone="info" label={t('states.tabLoading')} />
        </div>
        <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
          {description ?? t('states.loadingBody')}
        </p>
        <div className="grid grid-cols-1 gap-3 pt-1 sm:grid-cols-3">
          <Skeleton height="64px" />
          <Skeleton height="64px" />
          <Skeleton height="64px" />
        </div>
      </div>
    );
  }

  const config = {
    empty: {
      icon: <FolderOpen className="h-5 w-5" style={{ color: 'var(--status-info)' }} aria-hidden="true" />,
      tone: 'info' as const,
      badge: t('states.tabEmpty'),
      defaultTitle: t('states.emptyTitle'),
      defaultDesc: t('states.emptyBody'),
      role: 'status' as const,
    },
    error: {
      icon: <AlertOctagon className="h-5 w-5" style={{ color: 'var(--status-error)' }} aria-hidden="true" />,
      tone: 'error' as const,
      badge: t('states.tabError'),
      defaultTitle: t('states.errorTitle'),
      defaultDesc: t('states.errorBody'),
      role: 'alert' as const,
    },
    permission_denied: {
      icon: <Lock className="h-5 w-5" style={{ color: 'var(--status-error)' }} aria-hidden="true" />,
      tone: 'error' as const,
      badge: t('states.tabDenied'),
      defaultTitle: t('states.deniedTitle'),
      defaultDesc: t('states.deniedBody'),
      role: 'alert' as const,
    },
    unavailable: {
      icon: <ShieldAlert className="h-5 w-5" style={{ color: 'var(--status-error)' }} aria-hidden="true" />,
      tone: 'error' as const,
      badge: t('states.tabUnavailable'),
      defaultTitle: t('states.unavailableTitle'),
      defaultDesc: t('states.unavailableBody'),
      role: 'status' as const,
    },
    abstention: {
      icon: <Ban className="h-5 w-5" style={{ color: 'var(--status-warning)' }} aria-hidden="true" />,
      tone: 'warning' as const,
      badge: t('states.tabAbstention'),
      defaultTitle: t('states.abstentionTitle'),
      defaultDesc: t('states.abstentionBody'),
      role: 'status' as const,
    },
  }[kind];

  return (
    <div
      role={config.role}
      className="tm-card p-5"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <div
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--radius-btn)] border"
            style={{
              backgroundColor: 'var(--surface-elevated)',
              borderColor: 'var(--border)',
            }}
          >
            {config.icon}
          </div>
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold" style={{ color: 'var(--text-primary)' }}>
                {title ?? config.defaultTitle}
              </h3>
              <StatusBadge tone={config.tone} label={config.badge} />
            </div>
            <p className="text-xs leading-relaxed max-w-2xl" style={{ color: 'var(--text-secondary)' }}>
              {description ?? config.defaultDesc}
            </p>
            {kind === 'abstention' && (
              <div className="pt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
                <span
                  className="inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] border px-2 py-1"
                  style={{
                    backgroundColor: 'var(--surface-subtle)',
                    borderColor: 'var(--border)',
                  }}
                >
                  <BidiValue mono>predicted_value: null</BidiValue>
                </span>
              </div>
            )}
            {metadata && <div className="pt-1">{metadata}</div>}
          </div>
        </div>
        {actionLabel && onAction && (
          <Button variant="secondary" size="sm" onClick={onAction}>
            {actionLabel}
          </Button>
        )}
      </div>
    </div>
  );
}
