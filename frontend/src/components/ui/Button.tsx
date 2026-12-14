import type { ButtonHTMLAttributes, ReactNode } from 'react';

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
