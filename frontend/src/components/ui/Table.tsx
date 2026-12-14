import type { HTMLAttributes, ReactNode, TableHTMLAttributes, TdHTMLAttributes, ThHTMLAttributes } from 'react';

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
