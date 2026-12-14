import { X } from 'lucide-react';
import { useEffect, useId, useRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/FormControls';

export interface DialogProps {
  readonly open: boolean;
  readonly onOpenChange: (open: boolean) => void;
  readonly title: string;
  readonly description?: string;
  readonly children: ReactNode;
  readonly className?: string;
  readonly drawer?: boolean;
}

/**
 * Native HTML <dialog> modal / drawer primitive following Modern Web Guidance:
 * - Uses showModal() for native top-layer placement, inert background, Escape, and focus restoration.
 * - Resets dialog.returnValue on close so stale return values never leak.
 * - Supports backdrop click dismissal cleanly via native DOM listener.
 */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  className = '',
  drawer = false,
}: DialogProps) {
  const { t } = useTranslation();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();
  const descriptionId = useId();

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;

    if (open) {
      if (!el.open) {
        if (typeof el.showModal === 'function') {
          el.showModal();
        } else {
          el.setAttribute('open', '');
        }
      }
    } else if (el.open) {
      if (typeof el.close === 'function') {
        el.close();
      } else {
        el.removeAttribute('open');
      }
      el.returnValue = '';
    }
  }, [open]);

  useEffect(() => {
    const el = dialogRef.current;
    if (!el) return;

    const handleClose = () => {
      el.returnValue = '';
      onOpenChange(false);
    };

    const handleBackdropClick = (e: globalThis.MouseEvent) => {
      if (e.target !== el) return;
      const rect = el.getBoundingClientRect();
      const clickedOutside =
        e.clientX < rect.left ||
        e.clientX > rect.right ||
        e.clientY < rect.top ||
        e.clientY > rect.bottom;
      if (clickedOutside) {
        onOpenChange(false);
      }
    };

    el.addEventListener('close', handleClose);
    el.addEventListener('click', handleBackdropClick);
    return () => {
      el.removeEventListener('close', handleClose);
      el.removeEventListener('click', handleBackdropClick);
    };
  }, [onOpenChange]);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      aria-describedby={description ? descriptionId : undefined}
      className={`${drawer ? 'tm-drawer' : 'm-auto w-full'} ${className}`}
    >
      <div className="flex h-full flex-col">
        <div
          className="flex items-start justify-between gap-3 border-b px-5 py-4"
          style={{ borderColor: 'var(--border)' }}
        >
          <div>
            <h2
              id={titleId}
              className="text-base font-semibold tracking-[-0.01em]"
              style={{ color: 'var(--text-primary)' }}
            >
              {title}
            </h2>
            {description && (
              <p
                id={descriptionId}
                className="mt-1 text-xs leading-relaxed"
                style={{ color: 'var(--text-secondary)' }}
              >
                {description}
              </p>
            )}
          </div>
          <Button
            variant="ghost"
            size="icon"
            aria-label={t('common.close')}
            onClick={() => onOpenChange(false)}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>
        <div className="flex-1 overflow-y-auto px-5 py-4">{children}</div>
      </div>
    </dialog>
  );
}
