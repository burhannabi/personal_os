import { expect, test } from "@playwright/test";

test("multi-agent orchestrator and HITL action center flow: selective trace, inline approve, action center reject, and task tracking", async ({
  page,
}) => {
  const email = `act-e2e-${Date.now()}@example.com`;
  const password = "StrongActionPassword!123";

  // 1. Register user and verify Action Center nav link
  await page.goto("/register");
  await page.fill("#full_name", "Action E2E");
  await page.fill("#email", email);
  await page.fill("#password", password);
  await page.fill("#confirm_password", password);
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/\/$/);
  await expect(page.locator('a[href="/actions"]').first()).toBeVisible();

  // 2. Ask AI Workspace to create a high-priority task -> triggers selective planner + HITL interrupt
  await page.click('a[href="/workspace"]');
  await expect(page).toHaveURL(/\/workspace$/);
  await page.fill("#chat-prompt-input", "Create a task to implement key rotation urgent");
  await page.click('button:has-text("Send Prompt")');

  await expect(page.getByText("2 messages persisted")).toBeVisible({ timeout: 10_000 });
  const traceBar = page.getByTestId("agent-orchestration-trace");
  await expect(traceBar).toContainText("Orchestrator (action_request): memory, research, planning");

  const interruptCard = page.getByTestId("hitl-interrupt-card");
  await expect(interruptCard).toBeVisible();
  await expect(interruptCard).toContainText("Implement key rotation urgent");
  await expect(interruptCard).toContainText("create_task");

  // 3. Approve inline in Workspace -> creates high-priority task and clears pending interrupt
  await interruptCard.getByRole("button", { name: "Approve & Execute" }).click();
  await expect(
    page.getByText('Approved & created task "Implement key rotation urgent" (high).'),
  ).toBeVisible();
  await expect(page.getByTestId("hitl-interrupt-card")).toHaveCount(0);

  // 4. Ask Workspace to draft a GitHub issue -> navigate to Action Center to reject it
  await page.fill("#chat-prompt-input", "Draft a GitHub issue for optimizing Qdrant batching");
  await page.click('button:has-text("Send Prompt")');
  await expect(page.getByText("4 messages persisted")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByTestId("hitl-interrupt-card")).toBeVisible();

  await page.click('a:has-text("Review in Action Center")');
  await expect(page).toHaveURL(/\/actions$/);

  // Reject pending draft action in Action Center with reviewer note
  const noteInput = page.getByLabel("Decision note for Optimizing Qdrant batching");
  await noteInput.fill("Defer to Phase 6");
  await page.getByRole("button", { name: "Reject" }).first().click();
  await expect(page.getByText('Rejected action "Optimizing Qdrant batching".')).toBeVisible();
  await expect(page.getByText("Note: Defer to Phase 6")).toBeVisible();

  // 5. Verify approved task appears in Workspace Tasks, mark done, and delete
  const taskCard = page.locator('[data-testid^="task-card-"]').first();
  await expect(taskCard).toContainText("Implement key rotation urgent");
  await expect(taskCard).toContainText("Created by Approved AI Action");

  await page.getByLabel("Status for Implement key rotation urgent").selectOption("done");
  await expect(taskCard.getByText("done", { exact: true }).first()).toBeVisible();

  await page.getByLabel("Delete task Implement key rotation urgent").click();
  await expect(page.getByText("Task deleted.")).toBeVisible();
});
