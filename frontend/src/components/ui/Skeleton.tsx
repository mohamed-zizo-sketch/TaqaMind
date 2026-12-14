import type { HTMLAttributes } from 'react';

export interface SkeletonProps extends HTMLAttributes<HTMLDivElement> {
  readonly height?: string;
  readonly width?: string;
}

export function Skeleton({
  height = '16px',
  width = '100%',
  className = '',
  style,
  ...rest
}: SkeletonProps) {
  return (
    <div
      aria-hidden="true"
      className={`rounded-[var(--radius-sm)] animate-pulse ${className}`}
      style={{
        height,
        width,
        backgroundColor: 'var(--surface-elevated)',
        ...style,
      }}
      {...rest}
    />
  );
}
