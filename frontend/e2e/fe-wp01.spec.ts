import fs from 'node:fs';
import path from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

const SCREENSHOT_DIR = process.env.FE_WP01_SCREENSHOT_DIR ?? '';
const RECORDING_DIR = process.env.FE_WP01_RECORDING_DIR ?? '';

async function maybeCapture(page: Page, filename: string): Promise<void> {
  if (!SCREENSHOT_DIR) return;
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, filename),
    fullPage: true,
  });
}

async function assertNoHorizontalOverflow(page: Page): Promise<void> {
  const metrics = await page.evaluate(() => {
    const innerWidth = window.innerWidth;
    const offenders = Array.from(document.querySelectorAll('*'))
      .filter((el) => {
        const rect = el.getBoundingClientRect();
        return rect.right > innerWidth + 1 && rect.width > 0 && rect.height > 0;
      })
      .slice(0, 6)
      .map((el) => ({
        tag: el.tagName,
        className: typeof el.className === 'string' ? el.className : '',
        right: Math.round(el.getBoundingClientRect().right),
        width: Math.round(el.getBoundingClientRect().width),
      }));
    return {
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth,
      offenders,
    };
  });
  expect(
    metrics.scrollWidth,
    `Horizontal overflow detected (innerWidth=${metrics.innerWidth}): ${JSON.stringify(metrics.offenders)}`,
  ).toBeLessThanOrEqual(metrics.innerWidth + 1);
}

async function assertAxeClean(page: Page, label: string): Promise<void> {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();
  const blocking = results.violations.filter(
    (v) => v.impact === 'critical' || v.impact === 'serious',
  );
  expect(
    blocking,
    `Axe blocking violations on ${label}: ${JSON.stringify(blocking, null, 2)}`,
  ).toEqual([]);
}

async function assertRealVideoLoaded(page: Page, expectedFilename: string): Promise<void> {
  const video = page.locator('video').first();
  await expect(video).toBeVisible();
  const src = await video.getAttribute('src');
  expect(src).toContain(expectedFilename);

  await expect
    .poll(
      async () =>
        video.evaluate((el) => {
          const v = el as HTMLVideoElement;
          return { readyState: v.readyState, duration: v.duration, videoWidth: v.videoWidth };
        }),
      { timeout: 10_000 },
    )
    .toMatchObject({
      readyState: expect.any(Number),
    });

  const info = await video.evaluate((el) => {
    const v = el as HTMLVideoElement;
    return { readyState: v.readyState, duration: v.duration, videoWidth: v.videoWidth };
  });
  expect(info.readyState).toBeGreaterThanOrEqual(1);
  expect(info.duration).toBeGreaterThan(0);
  expect(info.videoWidth).toBeGreaterThan(0);
}

const ALL_SCREEN_CAPTURES: readonly { route: string; shot: string; label: string; axe?: boolean }[] = [
  { route: '/', shot: '01-landing.png', label: 'landing', axe: true },
  { route: '/login', shot: '02-login.png', label: 'login', axe: true },
  { route: '/gateway', shot: '03-industry-gateway.png', label: 'gateway', axe: true },
  { route: '/intro/iron', shot: '04a-intro-iron.png', label: 'intro-iron', axe: true },
  { route: '/intro/food_beverage', shot: '04b-intro-food-beverage.png', label: 'intro-food-beverage' },
  { route: '/intro/textile', shot: '04c-intro-textile.png', label: 'intro-textile' },
  { route: '/workspace/overview', shot: '05-overview-dark-en.png', label: 'overview', axe: true },
  { route: '/workspace/factories', shot: '06-factories.png', label: 'factories', axe: true },
  { route: '/workspace/datasets', shot: '07-datasets.png', label: 'datasets', axe: true },
  { route: '/workspace/ml', shot: '08-ml-studio.png', label: 'ml-studio', axe: true },
  { route: '/workspace/analytics', shot: '09-business-analytics.png', label: 'analytics', axe: true },
  { route: '/workspace/optimization', shot: '10-optimization-studio.png', label: 'optimization', axe: true },
  { route: '/workspace/decisions', shot: '11-integrated-decisions.png', label: 'decisions', axe: true },
  { route: '/workspace/jobs', shot: '12-jobs-activity.png', label: 'jobs', axe: true },
  { route: '/workspace/reports', shot: '13-reports-evidence.png', label: 'reports', axe: true },
  { route: '/workspace/admin', shot: '14-admin.png', label: 'admin', axe: true },
  { route: '/workspace/settings', shot: '15-settings.png', label: 'settings', axe: true },
];

test.describe('TaqaMind Complete Product — Routes, Real Media, A11y, Themes, RTL & Responsive', () => {
  test('verifies all 17 screens, zero console/page errors, zero overflow, axe AA & all 4 real MP4 videos', async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });

    await page.setViewportSize({ width: 1440, height: 900 });

    for (const item of ALL_SCREEN_CAPTURES) {
      await page.goto(item.route, { waitUntil: 'networkidle' });
      await expect(page.locator('main h1').first()).toBeVisible();
      await assertNoHorizontalOverflow(page);

      if (item.route === '/') {
        await assertRealVideoLoaded(page, 'brand-720p-silent.mp4');
        // Verify ZERO persistent timeline slider on embedded hero video & clean lower-corner expand icon
        await expect(page.locator('[data-testid="brand-master-video"] > input[type="range"]')).toHaveCount(0);
        await expect(page.getByTestId('brand-master-video-expand')).toBeVisible();
      }
      if (item.route === '/intro/iron') await assertRealVideoLoaded(page, 'iron-720p-silent.mp4');
      if (item.route === '/intro/food_beverage') await assertRealVideoLoaded(page, 'food-beverage-720p-silent.mp4');
      if (item.route === '/intro/textile') {
        await assertRealVideoLoaded(page, 'textile-720p-silent.mp4');
        await expect(page.getByTestId('sector-video-textile-expand')).toBeVisible();
      }

      if (item.axe) {
        await assertAxeClean(page, item.label);
      }
      await maybeCapture(page, item.shot);
    }

    expect(errors).toEqual([]);
  });

  test('verifies Light mode, Arabic RTL, persistence, sidebar collapse, Semantic States dialog & error boundary', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/workspace/overview', { waitUntil: 'networkidle' });

    // Sidebar collapse
    const sidebar = page.getByTestId('workspace-sidebar');
    await page.getByTestId('sidebar-collapse-toggle').click();
    await expect(sidebar).toHaveAttribute('data-collapsed', 'true');
    await page.getByTestId('sidebar-collapse-toggle').click();
    await expect(sidebar).toHaveAttribute('data-collapsed', 'false');

    // Semantic States native <dialog>
    await page.getByTestId('open-states-dialog').click();
    const dialog = page.locator('dialog[open]');
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText('predicted_value: null');
    await assertAxeClean(page, 'semantic-states-dialog');
    await maybeCapture(page, '19-semantic-states-dialog.png');
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();

    // Light mode + persistence
    await page.getByTestId('theme-toggle').click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await assertNoHorizontalOverflow(page);
    await assertAxeClean(page, 'overview-light-en');
    await maybeCapture(page, '16-light-mode.png');

    // Dark Arabic RTL + chronological chart preservation
    await page.getByTestId('theme-toggle').click();
    await page.getByTestId('lang-toggle').click();
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
    await expect(page.locator('html')).toHaveAttribute('lang', 'ar');
    await expect(page.getByRole('heading', { name: 'نظرة عامة تنفيذية' })).toBeVisible();
    await expect(page.getByTestId('predictive-chart-plot')).toHaveAttribute('dir', 'ltr');
    await assertNoHorizontalOverflow(page);
    await assertAxeClean(page, 'overview-dark-ar-rtl');
    await maybeCapture(page, '17-arabic-rtl.png');

    // Verify clean fullscreen cinematic video viewer prevents duplicate playback and restores focus
    await page.goto('/', { waitUntil: 'networkidle' });
    const expandBtn = page.getByTestId('brand-master-video-expand');
    await expandBtn.click();
    const cinemaViewer = page.getByTestId('brand-master-video-viewer');
    await expect(cinemaViewer).toBeVisible();
    const embeddedPaused = await page
      .locator('[data-testid="brand-master-video"] > video')
      .evaluate((v) => (v as HTMLVideoElement).paused);
    expect(embeddedPaused).toBe(true);
    await maybeCapture(page, '20-fullscreen-video-viewer.png');
    await page.keyboard.press('Escape');
    await expect(cinemaViewer).toBeHidden();

    // Reset language and test reduced-motion + route error boundary
    await page.getByTestId('lang-toggle').click();
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto('/workspace/settings', { waitUntil: 'networkidle' });
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'reduced');
    await page.getByTestId('trigger-route-error').click();
    await expect(page.getByTestId('route-error-boundary')).toBeVisible();
    await page.getByRole('button', { name: /Return to Executive Overview/i }).click();
    await expect(page.getByRole('heading', { name: 'Executive Overview' })).toBeVisible();
  });

  test('verifies autonomous embedded video playback, loop wrap, viewer sync, favicons, route titles & Liquid Glass performance', async ({
    page,
    request,
  }) => {
    test.setTimeout(90_000);
    await page.setViewportSize({ width: 1440, height: 900 });

    // 1. Verify official favicon & manifest assets load HTTP 200 with non-zero payload
    const assetChecks = [
      '/favicon.svg',
      '/favicon.ico',
      '/favicon-32x32.png',
      '/favicon-16x16.png',
      '/apple-touch-icon.png',
      '/site.webmanifest',
    ];
    const faviconResults: Record<string, { status: number; bytes: number }> = {};
    for (const url of assetChecks) {
      const resp = await request.get(url);
      const body = await resp.body();
      expect(resp.status(), `Favicon asset ${url} must return 200`).toBe(200);
      expect(body.length, `Favicon asset ${url} must be non-empty`).toBeGreaterThan(100);
      faviconResults[url] = { status: resp.status(), bytes: body.length };
    }

    // 2. Navigate to Landing Page WITHOUT any user click and verify title + autonomous embedded video playback
    await page.goto('/', { waitUntil: 'domcontentloaded' });
    await expect(page).toHaveTitle('TaqaMind | Industrial Intelligence');

    const vidLocator = page.locator('[data-testid="brand-master-video"] > video');
    await expect(vidLocator).toBeVisible();

    // Wait until media starts advancing naturally without user interaction
    await page.waitForFunction(
      () => {
        const v = document.querySelector('[data-testid="brand-master-video"] > video') as HTMLVideoElement | null;
        return Boolean(v && !v.paused && v.readyState >= 3 && v.videoWidth > 0);
      },
      { timeout: 15_000 },
    );

    const readState = async () =>
      vidLocator.evaluate((el) => {
        const v = el as HTMLVideoElement;
        return {
          paused: v.paused,
          ended: v.ended,
          muted: v.muted,
          defaultMuted: v.defaultMuted,
          loop: v.loop,
          readyState: v.readyState,
          currentTime: Number(v.currentTime.toFixed(3)),
          duration: Number((v.duration || 0).toFixed(3)),
          videoWidth: v.videoWidth,
          videoHeight: v.videoHeight,
        };
      });

    const t0 = await readState();
    await page.waitForTimeout(1000);
    const t1 = await readState();
    await page.waitForTimeout(1000);
    const t2 = await readState();

    expect(t0.defaultMuted).toBe(true);
    expect(t0.muted).toBe(true);
    expect(t0.loop).toBe(true);
    expect(t1.paused).toBe(false);
    expect(t2.paused).toBe(false);
    const advanced1 = t1.currentTime > t0.currentTime || (t0.currentTime > t0.duration - 2 && t1.currentTime < 2);
    const advanced2 = t2.currentTime > t1.currentTime || (t1.currentTime > t1.duration - 2 && t2.currentTime < 2);
    expect(advanced1, `Expected t1 (${t1.currentTime}) to advance from t0 (${t0.currentTime})`).toBe(true);
    expect(advanced2, `Expected t2 (${t2.currentTime}) to advance from t1 (${t1.currentTime})`).toBe(true);

    // 3. Verify loop continuity near end of video
    await vidLocator.evaluate((el) => {
      const v = el as HTMLVideoElement;
      if (v.duration > 2) {
        v.currentTime = v.duration - 0.35;
      }
    });
    await page.waitForTimeout(950);
    const afterLoop = await readState();
    expect(afterLoop.paused).toBe(false);
    expect(afterLoop.currentTime).toBeLessThan(2.5);

    // 4. Verify unrelated UI interaction (hovering industry card) does NOT pause embedded hero video
    await page.hover('[data-testid="landing-sector-iron"]');
    await page.waitForTimeout(700);
    const afterHover = await readState();
    expect(afterHover.paused).toBe(false);

    // 5. Verify fullscreen viewer loads ORIGINAL full-audio master, prevents duplicate playback & resumes embedded video on close
    await page.getByTestId('brand-master-video-expand').click();
    const viewer = page.getByTestId('brand-master-video-viewer');
    await expect(viewer).toBeVisible();
    await expect(viewer.locator('video')).toHaveAttribute('src', /brand-720p\.mp4$/);
    await page.waitForTimeout(900);
    const duringViewerEmbedded = await readState();
    expect(duringViewerEmbedded.paused).toBe(true);
    await page.keyboard.press('Escape');
    await expect(viewer).toBeHidden();
    await page.waitForTimeout(900);
    const afterViewerClose = await readState();
    expect(afterViewerClose.paused).toBe(false);

    // 6. Verify accessible keyboard pause mechanism reveals on focus and pauses/resumes cleanly
    const a11yPauseBtn = page.getByTestId('brand-master-video-a11y-pause');
    await a11yPauseBtn.focus();
    await expect(a11yPauseBtn).toBeVisible();
    await a11yPauseBtn.press('Enter');
    await page.waitForTimeout(250);
    expect((await readState()).paused).toBe(true);
    await a11yPauseBtn.press('Enter');
    await page.waitForTimeout(450);
    expect((await readState()).paused).toBe(false);

    // 7. Verify Sector Intro embedded playback advances autonomously too
    await page.goto('/intro/textile', { waitUntil: 'domcontentloaded' });
    await expect(page).toHaveTitle('Textile Manufacturing | TaqaMind');
    await page.waitForFunction(
      () => {
        const v = document.querySelector('[data-testid="sector-video-textile"] > video') as HTMLVideoElement | null;
        return Boolean(v && !v.paused && v.readyState >= 3);
      },
      { timeout: 15_000 },
    );
    const introT0 = await page
      .locator('[data-testid="sector-video-textile"] > video')
      .evaluate((v) => (v as HTMLVideoElement).currentTime);
    await page.waitForTimeout(1000);
    const introT1 = await page
      .locator('[data-testid="sector-video-textile"] > video')
      .evaluate((v) => ({ paused: (v as HTMLVideoElement).paused, currentTime: (v as HTMLVideoElement).currentTime }));
    expect(introT1.paused).toBe(false);
    expect(introT1.currentTime).toBeGreaterThan(introT0);

    // 8. Verify Executive Overview route title & active Liquid Glass backdropFilter + runtime perf
    await page.goto('/workspace/overview', { waitUntil: 'networkidle' });
    await expect(page).toHaveTitle('Executive Overview | TaqaMind');
    const glassAndPerf = await page.evaluate(() => {
      const header = document.querySelector('header.tm-glass-bar');
      const card = document.querySelector('.tm-card');
      const navEntry = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined;
      return {
        headerBackdrop: header ? getComputedStyle(header).backdropFilter : 'none',
        cardBackdrop: card ? getComputedStyle(card).backdropFilter : 'none',
        domContentLoadedMs: navEntry ? Math.round(navEntry.domContentLoadedEventEnd) : null,
        loadEventMs: navEntry ? Math.round(navEntry.loadEventEnd) : null,
      };
    });
    expect(glassAndPerf.headerBackdrop).toContain('blur');
    expect(glassAndPerf.cardBackdrop).toContain('blur');

    if (SCREENSHOT_DIR) {
      const reportPath = path.join(path.dirname(SCREENSHOT_DIR), 'video_favicon_glass_verification.json');
      fs.writeFileSync(
        reportPath,
        JSON.stringify(
          {
            verifiedAtUtc: new Date().toISOString(),
            favicons: faviconResults,
            titles: {
              landing: 'TaqaMind | Industrial Intelligence',
              sectorIntro: 'Textile Manufacturing | TaqaMind',
              executiveOverview: 'Executive Overview | TaqaMind',
            },
            embeddedHeroPlayback: { t0, t1, t2, afterLoop, afterHover, duringViewerEmbedded, afterViewerClose },
            sectorIntroTextile: { t0: Number(introT0.toFixed(3)), t1: Number(introT1.currentTime.toFixed(3)) },
            liquidGlassAndPerf: glassAndPerf,
          },
          null,
          2,
        ),
      );
    }
  });

  test('verifies Tablet 1024x768 & Mobile 390x844 responsive layouts, drawer & zero overflow', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1024, height: 768 });
    await page.goto('/workspace/overview', { waitUntil: 'networkidle' });
    await assertNoHorizontalOverflow(page);
    await assertAxeClean(page, 'tablet-overview');

    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/', { waitUntil: 'networkidle' });
    await assertNoHorizontalOverflow(page);

    await page.goto('/workspace/overview', { waitUntil: 'networkidle' });
    await assertNoHorizontalOverflow(page);
    await assertAxeClean(page, 'mobile-overview');
    await maybeCapture(page, '18-mobile-390.png');

    await page.getByTestId('mobile-menu-button').click();
    const drawer = page.locator('dialog.tm-drawer[open]');
    await expect(drawer).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(drawer).toBeHidden();
  });

  test('records complete 19-point interactive owner walkthrough video when FE_WP01_RECORDING_DIR is set', async ({
    browser,
  }) => {
    test.skip(!RECORDING_DIR, 'Skipped unless FE_WP01_RECORDING_DIR is set');
    test.setTimeout(120_000);
    fs.mkdirSync(RECORDING_DIR, { recursive: true });

    const context = await browser.newContext({
      viewport: { width: 1280, height: 720 },
      recordVideo: {
        dir: RECORDING_DIR,
        size: { width: 1280, height: 720 },
      },
    });
    const page = await context.newPage();

    // 1-2. Landing Page + Master Brand Video
    await page.goto('http://127.0.0.1:4173/', { waitUntil: 'networkidle' });
    await page.waitForTimeout(1400);
    await page.evaluate(() => window.scrollBy(0, 560));
    await page.waitForTimeout(900);

    // 3. Demo Login -> signs into Gateway
    await page.goto('http://127.0.0.1:4173/login', { waitUntil: 'networkidle' });
    await page.waitForTimeout(800);
    await page.getByTestId('login-submit-button').click();
    await page.waitForURL('**/gateway');
    await page.waitForTimeout(900);

    // 4-5. Industry Gateway + All 3 Sector Videos
    await page.getByTestId('gateway-card-iron').getByRole('button').first().click();
    await page.waitForTimeout(700);
    await page.getByTestId('gateway-enter-intro-iron').click();
    await page.waitForURL('**/intro/iron');
    await page.waitForTimeout(1100);

    await page.getByTestId('intro-switch-food_beverage').click();
    await page.waitForURL('**/intro/food_beverage');
    await page.waitForTimeout(1100);

    await page.getByTestId('intro-switch-textile').click();
    await page.waitForURL('**/intro/textile');
    await page.waitForTimeout(1100);

    // 6-16. Complete Workspace Journey
    await page.getByTestId('intro-enter-workspace').click();
    await page.waitForURL('**/workspace/overview');
    await page.waitForTimeout(900);

    const workspaceRoutes = [
      '/workspace/factories',
      '/workspace/datasets',
      '/workspace/ml',
      '/workspace/analytics',
      '/workspace/optimization',
      '/workspace/decisions',
      '/workspace/jobs',
      '/workspace/reports',
      '/workspace/admin',
      '/workspace/settings',
    ];
    for (const r of workspaceRoutes) {
      await page.goto(`http://127.0.0.1:4173${r}`, { waitUntil: 'networkidle' });
      await page.waitForTimeout(750);
    }

    // 17-18. Light Theme & Arabic RTL on Executive Overview
    await page.goto('http://127.0.0.1:4173/workspace/overview', { waitUntil: 'networkidle' });
    await page.getByTestId('theme-toggle').click();
    await page.waitForTimeout(800);
    await page.getByTestId('theme-toggle').click();
    await page.getByTestId('lang-toggle').click();
    await page.waitForTimeout(900);
    await page.getByTestId('lang-toggle').click();

    // 19. Mobile Experience
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(600);
    await page.getByTestId('mobile-menu-button').click();
    await page.waitForTimeout(700);
    await page.keyboard.press('Escape');
    await page.waitForTimeout(400);

    const videoObj = page.video();
    await context.close();

    if (videoObj) {
      const rawPath = await videoObj.path();
      const targetPath = path.join(RECORDING_DIR, 'taqamind-complete-walkthrough.webm');
      if (fs.existsSync(targetPath)) fs.unlinkSync(targetPath);
      fs.renameSync(rawPath, targetPath);
    }
  });
});

// Verify the built route chunks with a controlled unauthenticated API response.
test.describe('Workspace mode isolation', () => {
  for (const mode of ['live', 'demo'] as const) {
    test(`${mode} loads only the selected workspace`, async ({ page }) => {
      test.setTimeout(60_000);
      const errors: string[] = [];
      const demoChunks: string[] = [];
      let requests = 0;
      page.on('pageerror', error => errors.push(error.message));
      page.on('request', request => {
        if (/\/Demo\w+Workspace-[\w-]+\.js$/.test(request.url())) demoChunks.push(request.url());
      });
      await page.addInitScript(value => localStorage.setItem('taqamind.runtimeMode', value), mode);
      await page.route('**/api/**', async route => {
        requests++;
        await route.fulfill({
          status: 401,
          json: { code: 'UNAUTHENTICATED', message: 'No session', request_id: 'workspace-test' },
        });
      });
      for (const name of ['Datasets', 'MlStudio', 'Analytics', 'Optimization', 'Decisions', 'Jobs', 'Reports']) {
        const path = name === 'MlStudio' ? 'ml' : name.toLowerCase();
        demoChunks.length = 0;
        requests = 0;
        await page.goto('/workspace/' + path, { waitUntil: 'networkidle' });
        await expect(page.locator('main').first()).toBeVisible();
        if (mode === 'live') {
          expect(requests).toBeGreaterThan(0);
          expect(demoChunks).toEqual([]);
        } else {
          expect(demoChunks).toHaveLength(1);
          expect(demoChunks[0]).toContain('/Demo' + name + 'Workspace-');
        }
        expect(errors).toEqual([]);
      }
    });
  }
});
