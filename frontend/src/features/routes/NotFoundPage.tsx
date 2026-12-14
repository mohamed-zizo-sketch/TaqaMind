import { Compass } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Card, CardContent } from '@/components/ui/DataDisplay';

export function NotFoundPage() {
  const { t } = useTranslation();

  return (
    <Card className="mx-auto my-12 max-w-lg">
      <CardContent className="pt-6 text-center space-y-4">
        <div
          className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border"
          style={{
            backgroundColor: 'var(--brand-tint)',
            borderColor: 'var(--brand-border)',
          }}
        >
          <Compass className="h-6 w-6" style={{ color: 'var(--brand-text)' }} aria-hidden="true" />
        </div>
        <div className="space-y-1.5">
          <h1 className="text-xl font-bold" style={{ color: 'var(--text-primary)' }}>
            {t('errors.notFoundTitle')}
          </h1>
          <p className="text-xs leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
            {t('errors.notFoundBody')}
          </p>
        </div>
        <div>
          <Link
            to="/workspace/overview"
            className="inline-flex h-9 items-center justify-center rounded-[var(--radius-btn)] px-4 text-xs font-semibold text-white"
            style={{
              backgroundColor: 'var(--brand-action)',
              border: '1px solid var(--brand-border)',
            }}
          >
            {t('errors.resetView')}
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}
