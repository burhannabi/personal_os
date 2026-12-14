import { expect, test } from "@playwright/test";

test("full-stack auth lifecycle: redirect, invalid login, register, audit trail, and logout", async ({
  page,
}) => {
  const uniqueEmail = `e2e-${Date.now()}@example.com`;
  const password = "StrongE2EPassword!123";

  // 1. Unauthenticated access to protected workspace redirects to /login
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);

  // 2. Invalid credentials render unified FastAPI error message
  await page.fill("#email", "nonexistent@example.com");
  await page.fill("#password", "WrongPassword123");
  await page.click('button[type="submit"]');
  await expect(page.getByText("Invalid email or password.")).toBeVisible();

  // 3. Navigate to /register and create a new account
  await page.click('a[href="/register"]');
  await expect(page).toHaveURL(/\/register$/);

  await page.fill("#full_name", "E2E Tester");
  await page.fill("#email", uniqueEmail);
  await page.fill("#password", password);
  await page.fill("#confirm_password", password);
  await page.click('button[type="submit"]');

  // 4. Redirects to authenticated dashboard with live PostgreSQL readiness & audit table
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByText("Welcome, E2E Tester")).toBeVisible();
  await expect(page.getByText("Role: admin")).toBeVisible();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.getByText("Hybrid RAG & Local AI Runtime")).toBeVisible();
  await expect(page.getByText("auth.login").first()).toBeVisible();
  await expect(page.getByText("auth.register").first()).toBeVisible();

  // 5. Inspect Settings & Security and filter audit logs
  await page.click('a[href="/settings"]');
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.getByText("Security Audit Explorer")).toBeVisible();
  await page.selectOption("#action-filter", "auth.login");
  // Admin sees both the earlier failed login attempt and the successful login
  await expect(page.locator("tbody tr")).toHaveCount(2);

  await page.selectOption("#action-filter", "auth.register");
  await expect(page.locator("tbody tr")).toHaveCount(1);

  // 6. Sign out revokes JWT session server-side and returns to /login
  await page.click('button:has-text("Sign Out")');
  await expect(page).toHaveURL(/\/login$/);

  // 7. Revisiting protected route without session redirects back to /login
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
});
