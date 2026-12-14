import { expect, test } from "@playwright/test";

test("memory center flow: workspace auto-capture, conflict supersession, provenance, merge, confidentiality, and purge", async ({
  page,
}) => {
  const email = `mem-e2e-${Date.now()}@example.com`;
  const password = "StrongMemoryPassword!123";

  // 1. Register user and verify Memory Center nav links exist
  await page.goto("/register");
  await page.fill("#full_name", "Memory E2E");
  await page.fill("#email", email);
  await page.fill("#password", password);
  await page.fill("#confirm_password", password);
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator('a[href="/memories"]').first()).toBeVisible();

  // 2. Open AI Workspace and trigger automatic memory capture
  await page.click('a[href="/workspace"]');
  await expect(page).toHaveURL(/\/workspace$/);
  await page.fill("#chat-prompt-input", "We use PostgreSQL as our database.");
  await page.click('button:has-text("Send Prompt")');
  await expect(page.getByText("2 messages persisted")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText(/Long-term memory updated: 1 saved/)).toBeVisible();

  // 3. Send conflicting preference -> auto-supersedes PostgreSQL with MongoDB
  await page.fill("#chat-prompt-input", "We decided to replace PostgreSQL with MongoDB.");
  await page.click('button:has-text("Send Prompt")');
  await expect(page.getByText("4 messages persisted")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText(/1 saved, 1 superseded/)).toBeVisible();

  // 4. Open Memory Center via notice link and verify provenance + superseded history
  await page.click('a:has-text("Inspect in Memory Center")');
  await expect(page).toHaveURL(/\/memories$/);
  await expect(page.getByText(/switched from PostgreSQL to MongoDB/i)).toBeVisible();

  // Expand "Why do you remember this?" provenance drawer on the active card
  await page.locator('button:has-text("Why do you remember this?")').first().click();
  await expect(
    page.getByText("We decided to replace PostgreSQL with MongoDB.").first(),
  ).toBeVisible();

  // Filter to superseded memories -> verify old PostgreSQL memory was preserved with history
  await page.selectOption('select[aria-label="Filter by status"]', "superseded");
  await expect(page.getByText(/PostgreSQL/i).first()).toBeVisible();
  await expect(page.getByText(/Superseded at/i).first()).toBeVisible();
  await page.selectOption('select[aria-label="Filter by status"]', "");

  // 5. Create two manual memories and consolidate/merge them into one
  await page.click('button:has-text("New Memory")');
  await page.fill("#mem-predicate", "uses_editor");
  await page.fill("#mem-object", "Neovim");
  await page.fill("#mem-content", "User edits code with Neovim.");
  await page.click('button:has-text("Save Memory")');
  await expect(page.getByText("User edits code with Neovim.")).toBeVisible();

  await page.click('button:has-text("New Memory")');
  await page.fill("#mem-predicate", "uses_shell");
  await page.fill("#mem-object", "zsh");
  await page.fill("#mem-content", "User works inside zsh.");
  await page.click('button:has-text("Save Memory")');
  await expect(page.getByText("User works inside zsh.")).toBeVisible();

  await page.getByLabel("Select memory User edits code with Neovim.").check();
  await page.getByLabel("Select memory User works inside zsh.").check();
  await page.fill(
    'input[aria-label="Consolidated memory summary"]',
    "User develops in Neovim inside zsh.",
  );
  await page.click('button:has-text("Consolidate Memories")');
  await expect(page.getByText("User develops in Neovim inside zsh.")).toBeVisible();
  await expect(page.getByText("merged (2)")).toBeVisible();

  // 6. Toggle confidentiality -> verify "Include confidential" filter hides/shows it
  await page
    .locator('button[aria-label="Toggle confidentiality for User develops in Neovim inside zsh."]')
    .click();
  await expect(page.getByText("confidential", { exact: true }).first()).toBeVisible();
  await page.getByLabel("Include confidential").uncheck();
  await expect(page.getByText("User develops in Neovim inside zsh.")).toHaveCount(0);
  await page.getByLabel("Include confidential").check();
  await expect(page.getByText("User develops in Neovim inside zsh.")).toBeVisible();

  // 7. Toggle auto-capture off and back on cleanly
  await page.click('button:has-text("Auto-Capture: On")');
  await expect(page.locator('button:has-text("Auto-Capture: Off")')).toBeVisible();
  await page.click('button:has-text("Auto-Capture: Off")');
  await expect(page.locator('button:has-text("Auto-Capture: On")')).toBeVisible();

  // 8. Purge all memories cleanly via two-step confirm
  await page.click('button:has-text("Purge All")');
  await page.click('button:has-text("Confirm Purge All")');
  await expect(page.getByText("No memories matched the active filters.")).toBeVisible();
});
