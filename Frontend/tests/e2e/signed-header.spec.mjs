import { test, expect } from '@playwright/test';

for (const [role, width, href] of [['student', 320, '/student-dashboard'], ['teacher', 1280, '/mymodules']]) {
  test(`${role} can reach their dashboard from the bottom of the home page`, async ({ page, context, baseURL }) => {
    await page.setViewportSize({ width, height: 720 });
    const user = { id: 'demo', username: 'Demo', role };
    const token = `e30.${Buffer.from(JSON.stringify({ sub: user.id, exp: 4102444800 })).toString('base64url')}.test`;
    await context.addCookies([{ name: 'token', value: token, url: baseURL }]);
    await page.addInitScript(user => sessionStorage.setItem('user', JSON.stringify(user)), user);
    await page.route('**/api/**', route => route.fulfill({ json: user }));
    await page.goto('/');
    const header = page.locator('header[data-auth-header]');
    const dashboard = header.getByRole('link', { name: 'Dashboard', exact: true });
    await expect(dashboard).toHaveAttribute('href', href);
    await page.locator('footer').scrollIntoViewIfNeeded();
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(720);
    await expect(dashboard).toBeInViewport({ ratio: 1 });
    await expect(header).toHaveCSS('position', 'sticky');
    await dashboard.focus();
    await page.keyboard.press('Tab');
    await expect(header.getByRole('button', { name: 'Account menu' })).toBeFocused();
  });
}
