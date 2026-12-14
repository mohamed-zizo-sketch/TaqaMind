import { AlertOctagon, RotateCcw } from 'lucide-react';
import { Component, type ErrorInfo, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { Button } from '@/components/ui/FormControls';

interface BoundaryProps {
  readonly children: ReactNode;
  readonly resetKey?: string | undefined;
}

interface BoundaryState {
  readonly hasError: boolean;
  readonly errorMessage: string;
}

class InnerErrorBoundary extends Component<
  BoundaryProps & {
    readonly onReset: () => void;
    readonly title: string;
    readonly body: string;
    readonly resetLabel: string;
  },
  BoundaryState
> {
  public override state: BoundaryState = {
    hasError: false,
    errorMessage: '',
  };

  public static getDerivedStateFromError(error: Error): BoundaryState {
    return {
      hasError: true,
      errorMessage: error.message || 'Unexpected rendering error',
    };
  }

  public override componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Error captured cleanly by route boundary without leaking outside the route
  }

  public override componentDidUpdate(prevProps: BoundaryProps): void {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, errorMessage: '' });
    }
  }

  private readonly handleReset = (): void => {
    this.setState({ hasError: false, errorMessage: '' });
    this.props.onReset();
  };

  public override render(): ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div
        role="alert"
        className="tm-card mx-auto my-8 max-w-xl p-6 space-y-4"
        data-testid="route-error-boundary"
      >
        <div className="flex items-start gap-3">
          <div
            className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[var(--radius-btn)] border"
            style={{
              backgroundColor: 'var(--status-error-bg)',
              borderColor: 'var(--status-error-border)',
            }}
          >
            <AlertOctagon className="h-5 w-5" style={{ color: 'var(--status-error)' }} aria-hidden="true" />
          </div>
          <div className="space-y-1">
            <h1 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
              {this.props.title}
            </h1>
            <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              {this.props.body}
            </p>
            <p
              className="mt-2 rounded-[var(--radius-sm)] border px-2.5 py-1.5 font-mono text-[11px]"
              style={{
                backgroundColor: 'var(--surface-subtle)',
                borderColor: 'var(--border)',
                color: 'var(--text-secondary)',
              }}
            >
              {this.state.errorMessage}
            </p>
          </div>
        </div>
        <div>
          <Button variant="primary" size="sm" onClick={this.handleReset}>
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>{this.props.resetLabel}</span>
          </Button>
        </div>
      </div>
    );
  }
}

export function RouteErrorBoundary({ children, resetKey }: BoundaryProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();

  return (
    <InnerErrorBoundary
      resetKey={resetKey}
      title={t('errors.boundaryTitle')}
      body={t('errors.boundaryBody')}
      resetLabel={t('errors.resetView')}
      onReset={() => {
        void navigate('/workspace/overview');
      }}
    >
      {children}
    </InnerErrorBoundary>
  );
}
