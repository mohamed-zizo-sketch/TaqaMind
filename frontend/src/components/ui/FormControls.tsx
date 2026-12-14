import { useId, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from 'react';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'outline-brand';
export type ButtonSize = 'sm' | 'md' | 'lg' | 'icon';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  readonly variant?: ButtonVariant;
  readonly size?: ButtonSize;
  readonly children: ReactNode;
}

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: 'h-8 px-3 text-xs gap-1.5',
  md: 'h-9 px-4 text-sm gap-2',
  lg: 'h-10 px-5 text-sm gap-2',
  icon: 'h-9 w-9 p-0',
};

export function Button({
  variant = 'secondary',
  size = 'md',
  className = '',
  type = 'button',
  disabled,
  style,
  children,
  ...rest
}: ButtonProps) {
  const variantStyles: Record<ButtonVariant, React.CSSProperties> = {
    primary: {
      background: 'var(--brand-gradient)',
      color: 'var(--text-inverse)',
      border: '1px solid var(--brand-border)',
      boxShadow: disabled ? 'none' : 'inset 0 1px 0 rgba(255,255,255,0.28), var(--brand-glow)',
    },
    secondary: {
      background: 'var(--glass-pill-bg)',
      color: 'var(--text-primary)',
      border: '1px solid var(--glass-border-strong)',
      boxShadow: 'inset 0 1px 0 var(--glass-inner-top), 0 4px 12px rgba(0,0,0,0.16)',
      backdropFilter: 'blur(14px) saturate(160%)',
      WebkitBackdropFilter: 'blur(14px) saturate(160%)',
    },
    ghost: {
      backgroundColor: 'transparent',
      color: 'var(--text-primary)',
      border: '1px solid transparent',
    },
    'outline-brand': {
      backgroundColor: 'var(--brand-tint)',
      color: 'var(--brand-text)',
      border: '1px solid var(--brand-border)',
      boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.10)',
    },
  };

  return (
    <button
      type={type}
      disabled={disabled}
      className={`inline-flex items-center justify-center rounded-[var(--radius-btn)] font-medium transition-all duration-150 cursor-pointer disabled:opacity-55 disabled:cursor-not-allowed hover:brightness-110 active:scale-[0.99] ${SIZE_CLASSES[size]} ${className}`}
      style={{ ...variantStyles[variant], ...style }}
      {...rest}
    >
      {children}
    </button>
  );
}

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
