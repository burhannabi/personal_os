import { expect, test } from "@playwright/test";

test("ai workspace flow: scoped prompt, SSE streaming, clickable citations, persistence, and delete", async ({
  page,
}) => {
  const email = `ws-e2e-${Date.now()}@example.com`;
  const password = "StrongWorkspacePassword!123";

  // 1. Register user
  await page.goto("/register");
  await page.fill("#full_name", "Workspace E2E");
  await page.fill("#email", email);
  await page.fill("#password", password);
  await page.fill("#confirm_password", password);
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/\/$/);

  // 2. Seed a project & document in Knowledge Library
  await page.click('a[href="/library"]');
  await page.click('button[aria-label="New Project"]');
  await page.fill("#project-name", "ATG Workspace");
  await page.click('button:has-text("Create Project")');
  await expect(page.getByText("/atg-workspace · 0 docs")).toBeVisible();

  await page.setInputFiles("#document-upload-input", {
    name: "atg_spec.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("# ATG Spec\nPostgreSQL + Qdrant + LangGraph.\n", "utf-8"),
  });
  await page.click('button:has-text("Upload Document")');
  await expect(page.getByText("/atg-workspace · 1 docs")).toBeVisible();

  // 3. Open AI Workspace and send scoped prompt
  await page.click('a[href="/workspace"]');
  await expect(page).toHaveURL(/\/workspace$/);
  await page.selectOption("#workspace-project-scope", { label: "ATG Workspace" });
  await page.fill("#chat-prompt-input", "Summarize my atg_spec project");
  await page.click('button:has-text("Send Prompt")');

  // 4. Verify SSE-streamed response and clickable citation persist
  await expect(page.getByText("2 messages persisted")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText("Supporting Sources")).toBeVisible();
  const citationLink = page.locator('a[href^="/library?doc="]', { hasText: "atg_spec.md" });
  await expect(citationLink).toBeVisible();

  // 5. Click citation link -> opens Knowledge Library inspector directly on that document
  await citationLink.click();
  await expect(page).toHaveURL(/\/library\?doc=/);
  await expect(page.locator("pre")).toContainText("PostgreSQL + Qdrant + LangGraph.");

  // 6. Return to AI Workspace, reload conversation from sidebar, send turn 2, and delete
  await page.click('a[href="/workspace"]');
  await page.getByRole("button", { name: /^Summarize my atg_spec project/ }).click();
  await expect(page.getByText("2 messages persisted")).toBeVisible();

  await page.fill("#chat-prompt-input", "Second turn follow up");
  await page.click('button:has-text("Send Prompt")');
  await expect(page.getByText("4 messages persisted")).toBeVisible({ timeout: 10_000 });

  await page.click('button[aria-label="Delete conversation Summarize my atg_spec project"]');
  await expect(page.getByText("No conversations yet.")).toBeVisible();
});
