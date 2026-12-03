import { expect, test, type Page } from '@playwright/test';
import { gotoApp } from './helpers';
import { installApiMocks } from './mocks';

// Browser innerText reflects CSS text-transform, so an uppercase-word check
// would flag legitimate headings such as "WEST PREMIER". Material Symbols
// ligatures use snake_case names; those are the reliable browser-side signal.
const LIGATURE_PATTERNS = [/[a-z]+_[a-z_]+/];

async function expectNoLigatureText(page: Page): Promise<void> {
  const text = await page.locator('body').innerText();
  for (const pattern of LIGATURE_PATTERNS) {
    expect(text).not.toMatch(pattern);
  }
}

async function expectBedFirst(page: Page, roomId: string, src: string): Promise<void> {
  const article = page.locator(`article#${roomId}`);
  await expect(article).toBeVisible();
  await expect(article.locator('img').first()).toHaveAttribute('src', src);
  await expect(article.locator('svg').first()).toBeVisible();
}

test.describe('room imagery and inline icons', () => {
  test('English rooms page leads with bed photos and has no icon ligatures', async ({ page }) => {
    await installApiMocks(page);
    await gotoApp(page, '/rooms');

    await expect(page.getByRole('heading', { name: /Choose your kind of calm/i })).toBeVisible();
    await expectBedFirst(page, 'superior', '/images/room-superior-3.webp');
    await expectBedFirst(page, 'deluxe', '/images/room-deluxe-2.webp');
    await expectNoLigatureText(page);
    // Scope to the label span: getByText also matches the wrapping amenity row.
    await expect(
      page.locator('article span.leading-snug').filter({ hasText: /^Ironing Facilities$/ }),
    ).toHaveCount(4);
    await expect(page.getByText('Ironing box')).toHaveCount(0);
  });

  test('Swahili rooms page keeps the same images and labels', async ({ page }) => {
    await installApiMocks(page);
    await gotoApp(page, '/sw/rooms');

    await expect(page.getByRole('heading', { name: /Chagua aina yako ya utulivu/i })).toBeVisible();
    await expectBedFirst(page, 'superior', '/images/room-superior-3.webp');
    await expectBedFirst(page, 'deluxe', '/images/room-deluxe-2.webp');
    await expectNoLigatureText(page);
    await expect(
      page.locator('article span.leading-snug').filter({ hasText: /^Vifaa vya kupasia$/ }),
    ).toHaveCount(4);
    await expect(page.getByText('Sanduku la pasi')).toHaveCount(0);
  });

  test('detail anchors open on the right room in both languages', async ({ page }) => {
    await installApiMocks(page);
    await gotoApp(page, '/rooms#deluxe');
    await expect(page.locator('article#deluxe')).toBeVisible();
    await expectNoLigatureText(page);

    await gotoApp(page, '/sw/rooms#en-suite');
    await expect(page.locator('article#en-suite')).toBeVisible();
    await expectNoLigatureText(page);
  });
});

test.describe('Deluxe feature row layout', () => {
  for (const width of [320, 375, 768, 1280]) {
    test(`keeps the icon box clear of the label at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await installApiMocks(page);
      await gotoApp(page, '/rooms');

      const deluxe = page.locator('article#deluxe');
      // Exact match skips the room description, which contains the same phrase
      // inside a longer sentence and would resolve to the whole amenity grid.
      const label = deluxe.getByText('Spacious room and bathroom', { exact: true });
      const row = label.locator('..');
      const iconBox = row.locator('.amenity-icon-box');

      await expect(iconBox).toBeVisible();
      const [icon, text] = await Promise.all([
        iconBox.boundingBox(),
        label.boundingBox(),
      ]);
      expect(icon).not.toBeNull();
      expect(text).not.toBeNull();
      if (icon && text) {
        expect(icon.width).toBeGreaterThan(0);
        expect(icon.x + icon.width).toBeLessThanOrEqual(text.x + 1);
      }
    });
  }
});
