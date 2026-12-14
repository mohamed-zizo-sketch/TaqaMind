import { RouterProvider } from 'react-router-dom';
import { DemoContextProvider } from '@/app/providers/DemoContextProvider';
import { I18nProvider } from '@/app/providers/I18nProvider';
import { LiveApiProvider } from '@/app/providers/LiveApiProvider';
import { MotionProvider } from '@/app/providers/MotionProvider';
import { PreferencesProvider } from '@/app/providers/PreferencesProvider';
import { ThemeProvider } from '@/app/providers/ThemeProvider';
import { router } from '@/app/router';

export function App() {
  return (
    <ThemeProvider>
      <MotionProvider>
        <PreferencesProvider>
          <I18nProvider>
            <LiveApiProvider>
              <DemoContextProvider>
                <RouterProvider router={router} />
              </DemoContextProvider>
            </LiveApiProvider>
          </I18nProvider>
        </PreferencesProvider>
      </MotionProvider>
    </ThemeProvider>
  );
}
