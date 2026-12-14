import * as SelectPrimitive from '@radix-ui/react-select';
import { Check, ChevronDown } from 'lucide-react';
import { useLocale } from '@/app/providers/I18nProvider';

export interface SelectOption {
  readonly value: string;
  readonly label: string;
}

export interface SelectProps {
  readonly value: string;
  readonly onValueChange: (value: string) => void;
  readonly options: readonly SelectOption[];
  readonly ariaLabel: string;
  readonly className?: string;
}

export function Select({
  value,
  onValueChange,
  options,
  ariaLabel,
  className = '',
}: SelectProps) {
  const { direction } = useLocale();

  return (
    <SelectPrimitive.Root value={value} onValueChange={onValueChange} dir={direction}>
      <SelectPrimitive.Trigger
        aria-label={ariaLabel}
        className={`tm-glass-pill inline-flex h-9 items-center justify-between gap-2 px-3 text-xs font-medium cursor-pointer transition-all hover:border-[var(--brand-border)] ${className}`}
        style={{
          color: 'var(--text-primary)',
        }}
      >
        <SelectPrimitive.Value />
        <SelectPrimitive.Icon>
          <ChevronDown className="h-3.5 w-3.5 opacity-80" aria-hidden="true" />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>

      <SelectPrimitive.Portal>
        <SelectPrimitive.Content
          position="popper"
          sideOffset={4}
          className="z-50 min-w-[180px] overflow-hidden rounded-[var(--radius-btn)] border p-1"
          style={{
            background: 'var(--surface-gradient)',
            backdropFilter: 'blur(18px) saturate(168%)',
            WebkitBackdropFilter: 'blur(18px) saturate(168%)',
            borderColor: 'var(--glass-border-strong)',
            color: 'var(--text-primary)',
            boxShadow: 'var(--shadow-dialog)',
          }}
        >
          <SelectPrimitive.Viewport>
            {options.map((opt) => (
              <SelectPrimitive.Item
                key={opt.value}
                value={opt.value}
                className="relative flex items-center justify-between gap-2 rounded-[6px] px-2.5 py-1.5 text-xs outline-none cursor-pointer data-[highlighted]:bg-[var(--surface-elevated)]"
              >
                <SelectPrimitive.ItemText>{opt.label}</SelectPrimitive.ItemText>
                <SelectPrimitive.ItemIndicator>
                  <Check className="h-3.5 w-3.5" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
                </SelectPrimitive.ItemIndicator>
              </SelectPrimitive.Item>
            ))}
          </SelectPrimitive.Viewport>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
  );
}
