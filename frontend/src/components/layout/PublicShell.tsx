import { useTranslation } from 'react-i18next';
import { Outlet } from 'react-router-dom';

export function PublicShell() {
  const { t } = useTranslation();

  return (
    <div className="min-h-dvh flex flex-col" style={{ backgroundColor: 'var(--bg)' }}>
      <a href="#main-content" className="skip-link">
        {t('common.skipToContent')}
      </a>
      <main id="main-content" className="flex-1 flex flex-col">
        <Outlet />
      </main>
    </div>
  );
}
