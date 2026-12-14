import * as TabsPrimitive from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';
import { useLocale } from '@/app/providers/I18nProvider';

export interface TabsProps {
  readonly value: string;
  readonly onValueChange: (value: string) => void;
  readonly children: ReactNode;
  readonly className?: string;
}

export function Tabs({ value, onValueChange, children, className = '' }: TabsProps) {
  const { direction } = useLocale();
  return (
    <TabsPrimitive.Root
      value={value}
      onValueChange={onValueChange}
      dir={direction}
      className={className}
    >
      {children}
    </TabsPrimitive.Root>
  );
}

export function TabsList({
  children,
  className = '',
  ariaLabel,
}: {
  readonly children: ReactNode;
  readonly className?: string;
  readonly ariaLabel?: string;
}) {
  return (
    <TabsPrimitive.List
      aria-label={ariaLabel}
      className={`tm-glass-tab-list inline-flex flex-wrap items-center gap-1 rounded-[var(--radius-btn)] p-1 ${className}`}
    >
      {children}
    </TabsPrimitive.List>
  );
}

export function TabsTrigger({
  value,
  children,
  className = '',
}: {
  readonly value: string;
  readonly children: ReactNode;
  readonly className?: string;
}) {
  return (
    <TabsPrimitive.Trigger
      value={value}
      className={`tm-glass-tab rounded-[7px] border border-transparent px-3.5 py-1.5 text-xs font-medium transition-all cursor-pointer text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-white/5 ${className}`}
    >
      {children}
    </TabsPrimitive.Trigger>
  );
}

export function TabsContent({
  value,
  children,
  className = '',
}: {
  readonly value: string;
  readonly children: ReactNode;
  readonly className?: string;
}) {
  return (
    <TabsPrimitive.Content value={value} className={`mt-4 outline-none ${className}`}>
      {children}
    </TabsPrimitive.Content>
  );
}
