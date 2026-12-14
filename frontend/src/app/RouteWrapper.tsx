import { useLiveApi } from '@/app/providers/LiveApiProvider';
import { Suspense, useEffect, type ComponentType, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { RouteErrorBoundary } from '@/app/RouteErrorBoundary';
import { StatePanel } from '@/components/ui/StatePanel';

function resolveDocumentTitle(pathname: string): string {
  switch (pathname) {
    case '/':
      return 'TaqaMind | Industrial Intelligence';
    case '/login':
      return 'Sign In | TaqaMind';
    case '/gateway':
      return 'Industry Gateway | TaqaMind';
    case '/intro/iron':
      return 'Iron & Steel | TaqaMind';
    case '/intro/food_beverage':
      return 'Food & Beverage | TaqaMind';
    case '/intro/textile':
      return 'Textile Manufacturing | TaqaMind';
    case '/workspace/overview':
      return 'Executive Overview | TaqaMind';
    case '/workspace/factories':
      return 'Factories | TaqaMind';
    case '/workspace/datasets':
      return 'Data Workspace | TaqaMind';
    case '/workspace/ml':
      return 'Machine Learning Studio | TaqaMind';
    case '/workspace/analytics':
      return 'Business Analytics | TaqaMind';
    case '/workspace/optimization':
      return 'Optimization Studio | TaqaMind';
    case '/workspace/decisions':
      return 'Integrated Decisions | TaqaMind';
    case '/workspace/jobs':
      return 'Jobs & Activity | TaqaMind';
    case '/workspace/reports':
      return 'Reports & Evidence | TaqaMind';
    case '/workspace/admin':
      return 'Administration | TaqaMind';
    case '/workspace/settings':
      return 'Settings | TaqaMind';
    default:
      return 'TaqaMind | Industrial Intelligence';
  }
}

export function RouteWrapper({ children }: { readonly children: ReactNode }) {
  const location = useLocation();

  useEffect(() => {
    document.title = resolveDocumentTitle(location.pathname);
  }, [location.pathname]);

  return (
    <RouteErrorBoundary resetKey={location.pathname}>
      <Suspense fallback={<StatePanel kind="loading" />}>{children}</Suspense>
    </RouteErrorBoundary>
  );
}

/** Only explicit demo mode can mount fixtures. A live error stays in live mode. */
export function WorkspaceMode({
  live: Live, demo: Demo, scoped = false,
}: {
  live: ComponentType;
  demo: ComponentType;
  scoped?: boolean;
}) {
  const { runtimeMode, session, activeOrgId, activeFactoryId } = useLiveApi();
  if (runtimeMode === 'demo') return <Demo />;
  const key = scoped ? [session?.user_id, activeOrgId, activeFactoryId].join('/') : undefined;
  return <Live key={key} />;
}
