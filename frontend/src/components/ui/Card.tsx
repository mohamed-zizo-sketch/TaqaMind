import type { HTMLAttributes, ReactNode } from 'react';

export interface CardProps extends HTMLAttributes<HTMLDivElement> {
  readonly elevated?: boolean;
  readonly children: ReactNode;
}

export function Card({ elevated = false, className = '', children, ...rest }: CardProps) {
  return (
    <div
      className={`min-w-0 ${elevated ? 'tm-card-elevated' : 'tm-card'} ${className}`}
      {...rest}
    >
      {children}
    </div>
  );
}

export function CardHeader({
  className = '',
  children,
  ...rest
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={`flex flex-wrap items-start justify-between gap-3 px-5 pt-5 pb-3 ${className}`}
      {...rest}
    >
      {children}
    </div>
  );
}

export function CardTitle({
  className = '',
  children,
  ...rest
}: HTMLAttributes<HTMLHeadingElement>) {
  return (
    <h2
      className={`text-[1.0625rem] font-semibold tracking-[-0.01em] ${className}`}
      style={{ color: 'var(--text-primary)' }}
      {...rest}
    >
      {children}
    </h2>
  );
}

export function CardDescription({
  className = '',
  children,
  ...rest
}: HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p
      className={`text-xs leading-relaxed ${className}`}
      style={{ color: 'var(--text-secondary)' }}
      {...rest}
    >
      {children}
    </p>
  );
}

export function CardContent({
  className = '',
  children,
  ...rest
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={`px-5 pb-5 ${className}`} {...rest}>
      {children}
    </div>
  );
}
