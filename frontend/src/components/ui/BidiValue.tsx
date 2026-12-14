import type { ReactNode } from 'react';

export interface BidiValueProps {
  readonly children: ReactNode;
  readonly className?: string;
  readonly mono?: boolean;
  readonly 'data-testid'?: string;
}

/**
 * Isolates numbers, decimals, currency codes, physical units, and opaque IDs
 * inside RTL sentences without reversing characters or minus signs.
 */
export function BidiValue({ children, className = '', mono = false, 'data-testid': testId }: BidiValueProps) {
  return (
    <bdi
      dir="ltr"
      data-testid={testId}
      className={`tabular-nums inline break-words ${mono ? 'font-mono' : ''} ${className}`}
    >
      {children}
    </bdi>
  );
}
