import { expect, test, type Page } from '@playwright/test';

interface Snapshot {
  pwsid?: string;
  solid: number;
  dashed: number;
  traces: Array<{ id: string; river: string; miles: number; headwater?: string }>;
  riverLines: number;
}

const snapshot = (page: Page) =>
  page.evaluate(() => (window as unknown as { __upstream: { snapshot(): Snapshot } }).__upstream.snapshot());

async function search(page: Page, zip: string, pwsid: string): Promise<Snapshot> {
  await page.goto(`/?q=${zip}`);
  await expect(page.locator('#panel')).toBeVisible();
  await expect.poll(async () => (await snapshot(page)).pwsid).toBe(pwsid);
  await page.waitForTimeout(2500); // let lines and the trace animate in
  return snapshot(page);
}

test('opening map animates river pulses', async ({ page }) => {
  await page.goto('/');
  await expect.poll(async () => (await snapshot(page)).riverLines).toBeGreaterThan(100);
  const canvas = page.locator('#map canvas');
  const a = await canvas.screenshot();
  await page.waitForTimeout(700);
  const b = await canvas.screenshot();
  expect(a.equals(b)).toBe(false);
  await page.screenshot({ path: 'test-results/overview.png' });
});

test('New Orleans: the Mississippi, traced to its headwaters', async ({ page }) => {
  const s = await search(page, '70112', 'LA1071009');
  await expect(page.locator('#panel')).toContainText('Mississippi River');
  expect(s.solid).toBeGreaterThanOrEqual(1);
  const miss = s.traces.find((t) => t.river === 'Mississippi River');
  expect(miss?.miles).toBeGreaterThan(1900);
  expect(miss?.miles).toBeLessThan(2700);
  await page.screenshot({ path: 'test-results/new-orleans.png' });
});

test('Los Angeles: own aqueduct plus water bought from Metropolitan', async ({ page }) => {
  const s = await search(page, '90012', 'CA1910067');
  await expect(page.locator('#panel')).toContainText('Metropolitan Water');
  await expect(page.locator('#panel')).toContainText('Colorado River');
  expect(s.solid).toBeGreaterThanOrEqual(1);
  expect(s.dashed).toBeGreaterThanOrEqual(2);
  await page.screenshot({ path: 'test-results/los-angeles.png' });
});

test('Lubbock: lake, Ogallala wells and the Canadian River', async ({ page }) => {
  const s = await search(page, '79401', 'TX1520002');
  await expect(page.locator('#panel')).toContainText('Lake Alan Henry');
  await expect(page.locator('#panel')).toContainText('Lake Meredith');
  expect(s.solid).toBe(2);
  expect(s.dashed).toBeGreaterThanOrEqual(2);
  expect(s.traces.some((t) => t.river.includes('Canadian'))).toBe(true);
  await page.screenshot({ path: 'test-results/lubbock.png' });
});

test('New York: Catskill and Delaware reservoirs', async ({ page }) => {
  const s = await search(page, '10001', 'NY7003493');
  for (const name of ['Pepacton', 'Cannonsville', 'Ashokan']) await expect(page.locator('#panel')).toContainText(name);
  expect(s.solid + s.dashed).toBeGreaterThanOrEqual(6);
  await page.screenshot({ path: 'test-results/new-york.png' });
});
