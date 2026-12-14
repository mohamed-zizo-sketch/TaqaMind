import { createContext, useContext, useMemo, useState, type ReactNode } from 'react';
import { demoAdapter } from '@/adapters/demo/demoAdapter';
import type { FactorySummaryViewModel, OrganizationViewModel, SectorId } from '@/contracts/viewModels';

interface DemoContextValue {
  readonly organizations: readonly OrganizationViewModel[];
  readonly activeOrganization: OrganizationViewModel;
  readonly factories: readonly FactorySummaryViewModel[];
  readonly activeFactory: FactorySummaryViewModel;
  readonly activeSector: SectorId;
  readonly setActiveFactoryId: (factoryId: string) => void;
}

const DemoContext = createContext<DemoContextValue | null>(null);

export function DemoContextProvider({ children }: { readonly children: ReactNode }) {
  const organizations = demoAdapter.listOrganizations();
  const factories = demoAdapter.listFactories();
  const [activeFactoryId, setActiveFactoryId] = useState<string>(factories[0]!.factoryId);

  const activeOrganization = organizations[0]!;
  const activeFactory = factories.find((f) => f.factoryId === activeFactoryId) ?? factories[0]!;

  const value = useMemo(
    () => ({
      organizations,
      activeOrganization,
      factories,
      activeFactory,
      activeSector: activeFactory.sector,
      setActiveFactoryId,
    }),
    [organizations, activeOrganization, factories, activeFactory],
  );

  return <DemoContext.Provider value={value}>{children}</DemoContext.Provider>;
}

export function useDemoContext(): DemoContextValue {
  const ctx = useContext(DemoContext);
  if (!ctx) throw new Error('useDemoContext must be used within DemoContextProvider');
  return ctx;
}
