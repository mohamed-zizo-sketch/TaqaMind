// Synthetic loopback only. Never emit credentials, cookies, traces or request bodies.
import { chromium, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { exerciseReads } from './read-load.mjs';

const origin = 'https://127.0.0.1:4199';
const root = process.env.TQ_BROWSER_LAB;
const actors = JSON.parse(readFileSync(join(root, 'actors.json'), 'utf8'));
const headers = 'معرف المصنع,رقم الدفعة,تاريخ ووقت الإنتاج,خط الإنتاج,فئة المنتج,كمية الدفعة المخططة,كمية المواد الخام المخططة,درجة حرارة المعالجة المخططة,مدة المعالجة المخططة,الوردية المخططة,كمية الفاقد'.split(',');
const fields = 'factory_id,batch_id,production_timestamp,production_line_id,product_category,planned_batch_quantity_kg,planned_raw_material_kg,planned_processing_temp_c,planned_processing_duration_min,planned_shift,waste_quantity_kg'.split(',');
const units = {5:'kg', 6:'kg', 7:'degC', 8:'min', 10:'kg'};

function csv(training) {
  const rows = [headers.slice(0, training ? 11 : 10)];
  for (let i = 0; i < (training ? 60 : 4); i++) {
    const kg = 500 + (i * 97 % 1400);
    const date = new Date(Date.UTC(2025, 0, 1, i)).toISOString().replace('.000Z','+00:00');
    const row = [actors.factory, 'synthetic-bakery-'+i, date, 'LINE-'+i%2, 'SKU-'+i%3,
      kg, kg * 1.12, 186, 30 + i%5, 'morning'];
    if (training) row.push(kg * 0.035 + i%2);
    rows.push(row);
  }
  return { name: training ? 'تدريب.csv' : 'توقع.csv', mimeType:'text/csv',
    buffer:Buffer.from('\uFEFF'+rows.map(row => row.join(',')).join('\n')+'\n') };
}

async function approve(page, training) {
  for (let i=0; i<(training ? 11 : 10); i++) {
    const label = text => page.getByLabel(text+' for '+headers[i], {exact:true});
    await expect(label(training?'Mapping':'Prediction mapping')).toHaveValue(fields[i], {timeout:30000});
    if (units[i]) await label(training?'Unit':'Prediction unit').selectOption(units[i]);
  }
  if (training) await page.getByTestId('confirm-target').check();
  await page.getByTestId(training?'live-approve-mapping-btn':'live-approve-pred-mapping-btn').click();
}

const browser = await chromium.launch({headless:true, executablePath:process.env.TQ_EDGE_PATH});
const errors = [];
let stage;
function step(name) {
  stage = name;
  console.log('Journey:', name);
}
async function login(role, route) {
  step(role+' session and factory selection');
  const page = await browser.newPage({locale:'en-US'});
  page.setDefaultTimeout(60000);
  page.on('pageerror', () => errors.push('page'));
  page.on('response', r => {
    if (r.url().startsWith(origin+'/api/') && r.status()>=400 &&
        !(r.url().endsWith('/auth/session') && r.status()===401)) errors.push(r.status());
  });
  const id = name => page.getByTestId(name);
  const loginPage = await page.goto(origin+'/login');
  expect(loginPage.headers()['permissions-policy']).toContain('camera=()');
  expect(loginPage.headers()['x-frame-options']).toBe('DENY');
  await id('login-mode-live').click();
  await id('login-email').fill(actors[role][0]);
  await id('login-password').fill(actors[role][1]);
  await id('login-submit-button').click();
  await id('landing-account').waitFor();
  await page.reload();
  await id('landing-account').waitFor();
  await id('landing-explore-platform').click();
  const factories = await page.evaluate(async org => {
    const response = await fetch('/api/v1/organizations/'+org+'/factories');
    return {policy: response.headers.get('permissions-policy'), page: await response.json()};
  }, actors.org);
  expect(factories.policy).toContain('camera=()');
  expect(factories.page.items.map(row=>row.factory_id)).toEqual([actors.factory]);
  expect(factories.page.items[0].can_prepare).toBe(role==='analyst');
  await id('select-live-factory-'+actors.factory).click();
  await page.waitForURL('**/workspace/datasets');
  if (route!=='datasets') await page.goto(origin+'/workspace/'+route, {waitUntil:'networkidle'});
  return {page,id};
}
async function logout({page,id}) {
  const response = page.waitForResponse(r=>r.url().endsWith('/auth/logout'));
  await id('live-logout-button').click();
  expect((await response).status()).toBe(204);
  await page.waitForURL('**/login');
  await page.context().close();
}
async function action(page,button,suffix,expected=200) {
  const reply = page.waitForResponse(r=>r.url().endsWith(suffix) && r.request().method()==='POST');
  await button.click();
  expect((await reply).status()).toBe(expected);
}
try {
  const analyst = await login('analyst','datasets');
  const {page,id} = analyst;
  step('Arabic CSV and explicit training mapping');
  await id('live-dataset-file-input').setInputFiles(csv(true));
  await id('live-upload-dataset-btn').click();
  await approve(page,true);
  step('readiness and training');
  await id('live-run-readiness-btn').click();
  await expect(id('live-readiness-result')).toContainText(/\bready\b/i,{timeout:150000,useInnerText:true});
  await id('live-proceed-to-ml-btn').click();
  step('training admission');
  await action(page,id('live-train-submit-btn'),'/jobs',202);
  step('training completion');
  await page.getByText(/independent reviewer|separate reviewer/i).first().waitFor({timeout:240000});
  await expect(id('live-activate-model-btn')).toHaveCount(0);
  const review = await login('reviewer','ml');
  step('independent first activation');
  await review.id('review-checked').waitFor();
  await expect(review.id('live-activate-model-btn')).toBeDisabled();
  await review.id('review-checked').check();
  await review.id('live-activate-reason').fill('Disposable synthetic browser QA only.');
  await action(review.page,review.id('live-activate-model-btn'),'/activation');
  await review.id('review-checked').waitFor({state:'detached'});
  await logout(review);
  step('prediction and persistence');
  await page.goto(origin+'/workspace/ml',{waitUntil:'networkidle'});
  await id('new-prediction').click();
  await id('live-prediction-file-input').setInputFiles(csv(false));
  await id('live-upload-pred-csv-btn').click();
  await approve(page,false);
  await id('live-run-prediction-btn').click();
  const forecast = id('live-prediction-results');
  await expect(forecast).toContainText('4 / 4 batches estimated',{timeout:150000,useInnerText:true});
  const before = await forecast.innerText();
  await page.reload({waitUntil:'networkidle'});
  expect(await forecast.innerText()).toBe(before);
  step('cost and constrained handling scenario');
  await id('go-analytics').click();
  await id('plan-material').fill('5');
  await id('plan-current').fill('10');
  await action(page,id('estimate-cost'),'/cost');
  await id('cost-result').waitFor();
  await id('go-optimization').click();
  await id('plan-action').selectOption('weigh');
  for(const [key,value] of Object.entries({alternative:'6',capacity:'40',residual:'80',expense:'20'}))
    await id('plan-'+key).fill(value);
  await id('plan-confirm').check();
  await action(page,id('compare-plan'),'/scenario');
  await id('plan-result').waitFor();
  step('decision, report, reload and new session');
  await id('go-decisions').click();
  const note='اختبار حفظ التقرير '+Date.now();
  const saved=page.waitForResponse(r=>r.url().endsWith('/review-note') && r.request().method()==='POST');
  await id('decision-note').fill(note);
  expect((await saved).status()).toBe(200);
  await id('report-saved').waitFor();
  await id('go-reports').click();
  const verify = view => expect(view.id('factory-report')).toContainText(note,{timeout:30000});
  await verify(analyst);
  await page.reload();
  await verify(analyst);
  await logout(analyst);
  const fresh=await login('analyst','reports');
  await verify(fresh);
  step('authenticated read load');
  await exerciseReads(fresh.page,actors,root);
  await logout(fresh);
  if(errors.length) throw Error('Unexpected page or API error');
  console.log('LIVE_JOURNEY_PASS');
} catch(error) {
  console.error('Journey failed at',stage,error.name,errors);
  process.exitCode=1;
} finally {
  await browser.close();
}
