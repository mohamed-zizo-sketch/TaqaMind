import { MemoryRouter, useRoutes } from 'react-router-dom';
import { DemoContextProvider } from '@/app/providers/DemoContextProvider';
import { I18nProvider } from '@/app/providers/I18nProvider';
import { LiveApiProvider } from '@/app/providers/LiveApiProvider';
import { MotionProvider } from '@/app/providers/MotionProvider';
import { PreferencesProvider } from '@/app/providers/PreferencesProvider';
import { ThemeProvider } from '@/app/providers/ThemeProvider';
import { createAppRoutes } from '@/app/router';

function AppRoutesView() {
  return useRoutes(createAppRoutes());
}

export function TestRoutes({ initialPath }: { initialPath: string }) {
  return (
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
    </ThemeProvider>
  );
}
