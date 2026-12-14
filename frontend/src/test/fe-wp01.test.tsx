import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useRoutes } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { demoAdapter } from '@/adapters/demo/demoAdapter';
import { DEMO_BA_BREAKDOWN, SECTOR_CATALOG } from '@/adapters/demo/workspaceFixtures';
import { DemoContextProvider } from '@/app/providers/DemoContextProvider';
import { I18nProvider } from '@/app/providers/I18nProvider';
import { LiveApiProvider } from '@/app/providers/LiveApiProvider';
import { MotionProvider } from '@/app/providers/MotionProvider';
import { PreferencesProvider } from '@/app/providers/PreferencesProvider';
import { ThemeProvider } from '@/app/providers/ThemeProvider';
import { createAppRoutes } from '@/app/router';
import { StatePanel } from '@/components/ui/StatePanel';
import { OPERATION_AVAILABILITY, getOperationAvailability } from '@/contracts/operationAvailability';
import { ROUTE_INVENTORY } from '@/features/routes/routeInventory';

function AppRoutesView() {
  return useRoutes(createAppRoutes());
}

function renderAppAt(initialPath: string) {
  window.localStorage.clear();
  document.documentElement.removeAttribute('data-theme');
  document.documentElement.removeAttribute('dir');
  document.documentElement.removeAttribute('lang');
  document.documentElement.removeAttribute('data-motion');

  return render(
    <ThemeProvider>
      <MotionProvider>
        <PreferencesProvider>
          <I18nProvider>
            <LiveApiProvider>
              <DemoContextProvider>
                <MemoryRouter initialEntries={[initialPath]}>
                  <AppRoutesView />
                </MemoryRouter>
              </DemoContextProvider>
            </LiveApiProvider>
          </I18nProvider>
        </PreferencesProvider>
      </MotionProvider>
    </ThemeProvider>,
  );
}

describe('TaqaMind Contracts & Synthetic Demo Fixture Invariants', () => {
  it('captures all 24 accepted BE-WP03-A academic OpenAPI operations including model activation', () => {
    expect(OPERATION_AVAILABILITY).toHaveLength(24);
    expect(getOperationAvailability('activateModel')?.defaultScopeStatus).toBe('IMPLEMENTED_AND_VERIFIED');
    expect(getOperationAvailability('submitJob')?.defaultScopeStatus).toBe('IMPLEMENTED_AND_VERIFIED');
    expect(getOperationAvailability('uploadDataset')?.defaultScopeStatus).toBe('IMPLEMENTED_AND_VERIFIED');
    expect(getOperationAvailability('recordOperationalReview')?.defaultScopeStatus).toBe('IMPLEMENTED_AND_VERIFIED');
  });

  it('maintains internal arithmetic and scientific safety invariants across overview and BA fixtures', () => {
    const overview = demoAdapter.getExecutiveOverview();

    const baselineWaste = Number(overview.kpis.predictedWaste.baselineValue);
    const predictedWaste = Number(overview.kpis.predictedWaste.value);
    const unitRate = Number(overview.kpis.indicativeValue.approvedUnitRate.amount);
    const baselineCost = Number(overview.kpis.indicativeValue.baselineCost.amount);
    const projectedCost = Number(overview.kpis.indicativeValue.projectedCost.amount);
    const avoidedCost = Number(overview.kpis.indicativeValue.avoidedCost.amount);

    expect(baselineWaste * unitRate).toBeCloseTo(baselineCost, 2);
    expect(predictedWaste * unitRate).toBeCloseTo(projectedCost, 2);
    expect(baselineCost - projectedCost).toBeCloseTo(avoidedCost, 2);

    // BA breakdown sums exactly to baseline cost (EGP 24,850.00)
    const breakdownSum = DEMO_BA_BREAKDOWN.reduce((acc, row) => acc + row.costEgp, 0);
    expect(breakdownSum).toBe(24850);

    // Explicit abstention row with null predictedValue (never zero)
    const abstained = overview.predictionSamples.find((row) => row.status === 'abstained');
    expect(abstained).toBeDefined();
    expect(abstained?.predictedValue).toBeNull();

    // Opaque job_id distinct from nullable result_id
    for (const exec of overview.recentExecutions) {
      expect(exec.opaqueJobId).toMatch(/^job_/);
      expect(exec.resultId).toBeNull();
    }

    // Human review mandatory, no automatic actuation
    expect(overview.kpis.pendingDecisions.approvalRequired).toBe(true);
    expect(overview.kpis.pendingDecisions.automaticActuation).toBe(false);
  });

  it('defines all 15 complete interactive routes and all 3 cinematic sectors', () => {
    expect(ROUTE_INVENTORY).toHaveLength(15);
    expect(ROUTE_INVENTORY.every((r) => r.functionalInWp01 === true)).toBe(true);
    expect(SECTOR_CATALOG.map((s) => s.id)).toEqual(['iron', 'food_beverage', 'textile']);
  });
});

describe('Shared StatePanel Coverage', () => {
  it.each(['loading', 'empty', 'error', 'permission_denied', 'unavailable', 'abstention'] as const)(
    'renders accessible semantic state panel for %s',
    (kind) => {
      render(
        <I18nProvider>
          <StatePanel kind={kind} />
        </I18nProvider>,
      );

      if (kind === 'abstention') {
        expect(screen.getByText(/predicted_value: null/i)).toBeInTheDocument();
      } else if (kind === 'unavailable') {
        expect(screen.getByText(/submitJob UNAVAILABLE/i)).toBeInTheDocument();
      } else {
        expect(
          screen.getByRole(kind === 'error' || kind === 'permission_denied' ? 'alert' : 'status'),
        ).toBeInTheDocument();
      }
    },
  );
});

describe('Complete Public Website, Application Shell, Theme, RTL & Error Boundary', () => {
  it('renders complete Public Landing Page at / with brand video and three industries', async () => {
    renderAppAt('/');

    expect(
      await screen.findByRole('heading', { name: /Predict\. Optimize\./i }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('brand-master-video')).toBeInTheDocument();
    expect(screen.getByTestId('landing-sector-iron')).toBeInTheDocument();
    expect(screen.getByTestId('landing-sector-food_beverage')).toBeInTheDocument();
    expect(screen.getByTestId('landing-sector-textile')).toBeInTheDocument();
  });

  it('renders Executive Overview with consistent KPIs, toggles Light theme and Arabic RTL cleanly', async () => {
    const user = userEvent.setup();
    renderAppAt('/workspace/overview');

    expect(
      await screen.findByRole('heading', { name: 'Executive Overview' }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getAllByText('372.0 kg').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('EGP 18,600.00').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByTestId('submit-job-unavailable')).toBeDisabled();

    // Default Obsidian Crimson dark theme & LTR
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(document.documentElement.getAttribute('dir')).toBe('ltr');

    // Toggle to Light theme
    await user.click(screen.getByTestId('theme-toggle'));
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');

    // Toggle to Arabic RTL
    await user.click(screen.getByTestId('lang-toggle'));
    expect(document.documentElement.getAttribute('dir')).toBe('rtl');
    expect(document.documentElement.getAttribute('lang')).toBe('ar');
    expect(
      await screen.findByRole('heading', { name: 'نظرة عامة تنفيذية' }, { timeout: 5000 }),
    ).toBeInTheDocument();
  });

  it('opens the Semantic States native dialog and exposes abstention null semantics', async () => {
    const user = userEvent.setup();
    renderAppAt('/workspace/overview');

    const openBtn = await screen.findByTestId('open-states-dialog', {}, { timeout: 5000 });
    await user.click(openBtn);

    const dialogTitle = await screen.findByText('Semantic Scientific & System States');
    const dialogEl = dialogTitle.closest('dialog');
    expect(dialogEl).not.toBeNull();
    expect(within(dialogEl!).getByText(/predicted_value: null/i)).toBeInTheDocument();
  });

  it('catches route rendering errors inside RouteErrorBoundary and recovers to overview', async () => {
    const user = userEvent.setup();
    renderAppAt('/workspace/settings');

    const triggerBtn = await screen.findByTestId('trigger-route-error', {}, { timeout: 5000 });
    await user.click(triggerBtn);

    expect(await screen.findByTestId('route-error-boundary')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Return to Executive Overview/i }));
    expect(
      await screen.findByRole('heading', { name: 'Executive Overview' }, { timeout: 5000 }),
    ).toBeInTheDocument();
  });
});
