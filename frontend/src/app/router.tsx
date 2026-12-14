import { lazy } from 'react';
import { createBrowserRouter } from 'react-router-dom';
import { RouteWrapper } from '@/app/RouteWrapper';
import { PublicShell } from '@/components/layout/PublicShell';
import { WorkspaceShell } from '@/components/layout/WorkspaceShell';

const LandingPage = lazy(async () => {
  const mod = await import('@/features/public/LandingPage');
  return { default: mod.LandingPage };
});

const LoginPage = lazy(async () => {
  const mod = await import('@/features/auth/LoginPage');
  return { default: mod.LoginPage };
});

const IndustryGatewayPage = lazy(async () => {
  const mod = await import('@/features/gateway/IndustryGatewayPage');
  return { default: mod.IndustryGatewayPage };
});

const SectorIntroPage = lazy(async () => {
  const mod = await import('@/features/intro/SectorIntroPage');
  return { default: mod.SectorIntroPage };
});

const ExecutiveOverviewPage = lazy(async () => {
  const mod = await import('@/features/overview/ExecutiveOverviewPage');
  return { default: mod.ExecutiveOverviewPage };
});

const FactoriesPage = lazy(async () => {
  const mod = await import('@/features/factories/FactoriesPage');
  return { default: mod.FactoriesPage };
});

const DatasetsPage = lazy(async () => {
  const mod = await import('@/features/datasets/DatasetsPage');
  return { default: mod.DatasetsPage };
});

const MlStudioPage = lazy(async () => {
  const mod = await import('@/features/ml/MlStudioPage');
  return { default: mod.MlStudioPage };
});

const AnalyticsPage = lazy(async () => {
  const mod = await import('@/features/analytics/AnalyticsPage');
  return { default: mod.AnalyticsPage };
});

const OptimizationPage = lazy(async () => {
  const mod = await import('@/features/optimization/OptimizationPage');
  return { default: mod.OptimizationPage };
});

const DecisionsPage = lazy(async () => {
  const mod = await import('@/features/decisions/DecisionsPage');
  return { default: mod.DecisionsPage };
});

const JobsPage = lazy(async () => {
  const mod = await import('@/features/jobs/JobsPage');
  return { default: mod.JobsPage };
});

const ReportsPage = lazy(async () => {
  const mod = await import('@/features/reports/ReportsPage');
  return { default: mod.ReportsPage };
});

const AdminPage = lazy(async () => {
  const mod = await import('@/features/admin/AdminPage');
  return { default: mod.AdminPage };
});

const SettingsPage = lazy(async () => {
  const mod = await import('@/features/settings/SettingsPage');
  return { default: mod.SettingsPage };
});

const NotFoundPage = lazy(async () => {
  const mod = await import('@/features/routes/NotFoundPage');
  return { default: mod.NotFoundPage };
});

export function createAppRoutes() {
  return [
    {
      element: <PublicShell />,
      children: [
        {
          path: '/',
          element: (
            <RouteWrapper>
              <LandingPage />
            </RouteWrapper>
          ),
        },
        {
          path: '/login',
          element: (
            <RouteWrapper>
              <LoginPage />
            </RouteWrapper>
          ),
        },
        {
          path: '/gateway',
          element: (
            <RouteWrapper>
              <IndustryGatewayPage />
            </RouteWrapper>
          ),
        },
        {
          path: '/intro/:sector',
          element: (
            <RouteWrapper>
              <SectorIntroPage />
            </RouteWrapper>
          ),
        },
      ],
    },
    {
      path: '/workspace',
      element: <WorkspaceShell />,
      children: [
        {
          index: true,
          element: (
            <RouteWrapper>
              <ExecutiveOverviewPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'overview',
          element: (
            <RouteWrapper>
              <ExecutiveOverviewPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'factories',
          element: (
            <RouteWrapper>
              <FactoriesPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'datasets',
          element: (
            <RouteWrapper>
              <DatasetsPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'ml',
          element: (
            <RouteWrapper>
              <MlStudioPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'analytics',
          element: (
            <RouteWrapper>
              <AnalyticsPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'optimization',
          element: (
            <RouteWrapper>
              <OptimizationPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'decisions',
          element: (
            <RouteWrapper>
              <DecisionsPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'jobs',
          element: (
            <RouteWrapper>
              <JobsPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'reports',
          element: (
            <RouteWrapper>
              <ReportsPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'admin',
          element: (
            <RouteWrapper>
              <AdminPage />
            </RouteWrapper>
          ),
        },
        {
          path: 'settings',
          element: (
            <RouteWrapper>
              <SettingsPage />
            </RouteWrapper>
          ),
        },
      ],
    },
    {
      path: '*',
      element: <PublicShell />,
      children: [
        {
          path: '*',
          element: (
            <RouteWrapper>
              <NotFoundPage />
            </RouteWrapper>
          ),
        },
      ],
    },
  ];
}

export const router = createBrowserRouter(createAppRoutes());
