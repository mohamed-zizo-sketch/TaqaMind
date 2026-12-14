import { useId, type InputHTMLAttributes } from 'react';

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  readonly label?: string;
  readonly hint?: string;
  readonly error?: string;
}

export function Input({
  label,
  hint,
  error,
  id,
  className = '',
  ...rest
}: InputProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const hintId = hint ? `${inputId}-hint` : undefined;
  const errorId = error ? `${inputId}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(' ') || undefined;

  return (
    <div className="flex flex-col gap-1.5">
      {label && (
        <label
          htmlFor={inputId}
          className="text-xs font-medium"
          style={{ color: 'var(--text-secondary)' }}
        >
          {label}
        </label>
      )}
      <input
        id={inputId}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        className={`h-9 w-full rounded-[var(--radius-btn)] px-3 text-sm outline-none transition-colors ${className}`}
        style={{
          backgroundColor: 'var(--surface-subtle)',
          color: 'var(--text-primary)',
          border: `1px solid ${error ? 'var(--status-error)' : 'var(--border)'}`,
        }}
        {...rest}
      />
      {hint && !error && (
        <span id={hintId} className="text-xs" style={{ color: 'var(--text-secondary)' }}>
          {hint}
        </span>
      )}
      {error && (
        <span id={errorId} role="alert" className="text-xs font-medium" style={{ color: 'var(--status-error)' }}>
          {error}
        </span>
      )}
    </div>
  );
}
