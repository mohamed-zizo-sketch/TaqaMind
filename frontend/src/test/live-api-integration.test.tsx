import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useRoutes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  TaqaMindApiError,
  createIdempotencyKey,
  findResultByKind,
  taqamindApi,
  type LiveJobStatus,
} from '@/api/client';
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

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: {
      ...(status === 204 ? {} : { 'Content-Type': 'application/json' }),
      ...headers,
    },
  });
}

function renderLiveApp(initialPath: string) {
  window.localStorage.clear();
  window.sessionStorage.clear();
  window.localStorage.setItem('taqamind.runtimeMode', 'live');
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

describe('BE-WP03-A Live API Client & Security Contract Guarantees', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('rejects non-JSON SPA HTML fallbacks cleanly instead of treating them as live JSON', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response('<!doctype html><html></html>', {
        status: 200,
        headers: { 'Content-Type': 'text/html' },
      }),
    );
    await expect(taqamindApi.getLiveness()).rejects.toMatchObject({
      name: 'TaqaMindApiError',
      code: 'NON_JSON_RESPONSE',
    });
  });

  it('sends browser-managed credentials, X-CSRF-Token, and Idempotency-Key on mutations and retries bounded 429', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        jsonResponse(
          { code: 'RATE_LIMITED', message: 'Slow down', request_id: 'req-1' },
          429,
          { 'Retry-After': '0' },
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            job_id: 'job-1',
            state: 'queued',
            result_id: null,
            results: [],
            updated_at: '2026-12-06T10:00:00Z',
          },
          202,
        ),
      );

    const idemKey = createIdempotencyKey('test-job');
    const result = await taqamindApi.submitJob(
      'org-1',
      'fac-1',
      { kind: 'optimization', task_id: 'pre_production_waste_kg', scenario_id: 'scen-1' },
      'csrf-secret-token',
      idemKey,
    );

    expect(result.job_id).toBe('job-1');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [, init] = fetchMock.mock.calls[0]!;
    expect(init?.credentials).toBe('include');
    const headers = init?.headers as Record<string, string>;
    expect(headers['X-CSRF-Token']).toBe('csrf-secret-token');
    expect(headers['Idempotency-Key']).toBe(idemKey);
  });

  it('invokes onUnauthorized on HTTP 401 and preserves error metadata for 403/404/409/422/503', async () => {
    const onUnauthorized = vi.fn();
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse({ code: 'UNAUTHENTICATED', message: 'Login required', request_id: 'req-401' }, 401),
    );
    await expect(taqamindApi.listOrganizations(onUnauthorized)).rejects.toBeInstanceOf(TaqaMindApiError);
    expect(onUnauthorized).toHaveBeenCalledTimes(1);

    for (const status of [403, 404, 409, 422, 503] as const) {
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
        jsonResponse({ code: `ERR_${status}`, message: `Status ${status}`, request_id: `req-${status}` }, status),
      );
      await expect(taqamindApi.getJob('org-1', 'fac-1', 'job-x')).rejects.toMatchObject({
        status,
        code: `ERR_${status}`,
      });
    }
  });

  it('dispatches CEI succeeded job with result_id: null across all 4 typed results[] entries', () => {
    const ceiJob: LiveJobStatus = {
      job_id: 'cei-job-1',
      state: 'succeeded',
      result_id: null,
      updated_at: '2026-12-06T10:00:00Z',
      results: [
        { result_kind: 'prediction_execution', result_id: 'pred-1', content_sha256: 'a'.repeat(64) },
        { result_kind: 'indicative_financial_outcome', result_id: 'fin-1', content_sha256: 'b'.repeat(64) },
        { result_kind: 'optimization_result', result_id: 'opt-1', content_sha256: 'c'.repeat(64) },
        { result_kind: 'integrated_decision_evidence', result_id: 'ev-1', content_sha256: 'd'.repeat(64) },
      ],
    };

    expect(ceiJob.result_id).toBeNull();
    expect(findResultByKind(ceiJob.results, 'prediction_execution')?.result_id).toBe('pred-1');
    expect(findResultByKind(ceiJob.results, 'indicative_financial_outcome')?.result_id).toBe('fin-1');
    expect(findResultByKind(ceiJob.results, 'optimization_result')?.result_id).toBe('opt-1');
    expect(findResultByKind(ceiJob.results, 'integrated_decision_evidence')?.result_id).toBe('ev-1');
  });

  it('authenticates live on LoginPage, loads authorized factory, and never falls back to demo fixtures on error', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith('/api/v1/health/live')) return jsonResponse({ status: 'live' });
      if (url.endsWith('/api/v1/auth/session')) {
        return jsonResponse({ code: 'UNAUTHENTICATED', message: 'Not signed in', request_id: 'r0' }, 401);
      }
      if (url.endsWith('/api/v1/auth/login') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { identifier: string; password: string };
        if (body.password === 'wrong-pass') {
          return jsonResponse({ code: 'INVALID_CREDENTIALS', message: 'Bad credentials', request_id: 'r1' }, 401);
        }
        return jsonResponse({
          user_id: 'u-1',
          display_name: 'Synthetic Bakery Analyst',
          expires_at: '2026-12-06T14:00:00Z',
          csrf_token: 'csrf-tok-1',
        });
      }
      if (url.endsWith('/api/v1/organizations')) {
        return jsonResponse({
          items: [{ organization_id: 'org-bakery', name: 'Synthetic Bakery Org', mode: 'production' }],
          next_cursor: null,
        });
      }
      if (url.endsWith('/api/v1/scientific-tasks')) {
        return jsonResponse([
          {
            sector: 'food_beverage',
            process: 'bakery',
            task_id: 'pre_production_waste_kg',
            contract_version: '1.0',
            contract_fingerprint: 'fp-1',
            target_unit: 'kg',
            target_confirmation: 'confirmed',
            production_execution: 'unavailable_pending_authority',
            academic_demo_available: true,
          },
        ]);
      }
      if (url.endsWith('/api/v1/organizations/org-bakery/factories')) {
        return jsonResponse({
          items: [
            {
              factory_id: 'fac-bakery',
              organization_id: 'org-bakery',
              name: 'Synthetic Bakery',
              sector: 'food_beverage',
              mode: 'production',
            },
          ],
          next_cursor: null,
        });
      }
      if (url.includes('/datasets')) {
        return jsonResponse({ items: [], next_cursor: null });
      }
      return jsonResponse({ code: 'NOT_FOUND', message: 'Not found', request_id: 'r-nf' }, 404);
    });

    renderLiveApp('/login');

    const orgInput = await screen.findByTestId('login-org-id', {}, { timeout: 5000 });
    await user.type(orgInput, 'org-bakery');
    await user.type(screen.getByTestId('login-email'), 'analyst@example.test');
    await user.type(screen.getByTestId('login-password'), 'wrong-pass');
    await user.click(screen.getByTestId('login-submit-button'));

    // Never fakes login on 401
    expect(await screen.findByTestId('login-error-alert')).toHaveTextContent('HTTP 401');

    // Valid credentials authenticate and load authorized Synthetic Bakery factory
    await user.clear(screen.getByTestId('login-password'));
    await user.type(screen.getByTestId('login-password'), 'valid-pass');
    await user.click(screen.getByTestId('login-submit-button'));

    await waitFor(
      () => {
        expect(screen.getByTestId('live-factory-card-fac-bakery')).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    expect(
      within(screen.getByTestId('live-factory-card-fac-bakery')).getByRole('heading', {
        name: 'Synthetic Bakery',
      }),
    ).toBeInTheDocument();
  });
});

