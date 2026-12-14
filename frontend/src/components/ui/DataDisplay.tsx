import type { HTMLAttributes, ReactNode, TableHTMLAttributes, TdHTMLAttributes, ThHTMLAttributes } from 'react';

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

export function TableContainer({
  children,
  className = '',
  ariaLabel = 'Scrollable data table',
}: {
  readonly children: ReactNode;
  readonly className?: string;
  readonly ariaLabel?: string;
}) {
  return (
    <div
      role="region"
      aria-label={ariaLabel}
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      className={`w-full overflow-x-auto rounded-[var(--radius-btn)] border ${className}`}
      style={{ borderColor: 'var(--border)' }}
    >
      {children}
    </div>
  );
}

export function Table({
  children,
  className = '',
  ...rest
}: TableHTMLAttributes<HTMLTableElement>) {
  return (
    <table className={`w-full border-collapse text-start text-xs ${className}`} {...rest}>
      {children}
    </table>
  );
}

export function TableHead({
  children,
  className = '',
  ...rest
}: HTMLAttributes<HTMLTableSectionElement>) {
  return (
    <thead
      className={className}
      style={{
        backgroundColor: 'var(--surface-subtle)',
        borderBottom: '1px solid var(--border)',
      }}
      {...rest}
    >
      {children}
    </thead>
  );
}

export function TableBody({
  children,
  className = '',
  ...rest
}: HTMLAttributes<HTMLTableSectionElement>) {
  return (
    <tbody className={`divide-y divide-[var(--border)] ${className}`} {...rest}>
      {children}
    </tbody>
  );
}

export function TableRow({
  children,
  className = '',
  ...rest
}: HTMLAttributes<HTMLTableRowElement>) {
  return (
    <tr
      className={`transition-colors hover:bg-[var(--surface-elevated)]/60 ${className}`}
      {...rest}
    >
      {children}
    </tr>
  );
}

export function TableHeaderCell({
  children,
  className = '',
  scope = 'col',
  ...rest
}: ThHTMLAttributes<HTMLTableCellElement>) {
  return (
    <th
      scope={scope}
      className={`px-3.5 py-2.5 text-start text-[11px] font-semibold uppercase tracking-[0.04em] whitespace-nowrap ${className}`}
      style={{ color: 'var(--text-secondary)' }}
      {...rest}
    >
      {children}
    </th>
  );
}

export function TableCell({
  children,
  className = '',
  ...rest
}: TdHTMLAttributes<HTMLTableCellElement>) {
  return (
    <td
      className={`px-3.5 py-3 align-middle text-xs ${className}`}
      style={{ color: 'var(--text-primary)' }}
      {...rest}
    >
      {children}
    </td>
  );
}
