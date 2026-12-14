import { expect, test } from "@playwright/test";

test("knowledge library lifecycle: project creation, upload, dedup, preview, versioning, and delete", async ({
  page,
}) => {
  const email = `lib-e2e-${Date.now()}@example.com`;
  const password = "StrongLibraryPassword!123";

  // 1. Register user & enter workspace
  await page.goto("/register");
  await page.fill("#full_name", "Library E2E");
  await page.fill("#email", email);
  await page.fill("#password", password);
  await page.fill("#confirm_password", password);
  await page.click('button[type="submit"]');
  await expect(page).toHaveURL(/\/$/);

  // 2. Navigate to Knowledge Library
  await page.click('a[href="/library"]');
  await expect(page).toHaveURL(/\/library$/);
  await expect(page.getByRole("heading", { name: "Knowledge Library" })).toBeVisible();

  // 3. Create a project
  await page.click('button[aria-label="New Project"]');
  await page.fill("#project-name", "ATG Knowledge");
  await page.fill("#project-description", "Design notes and architecture");
  await page.click('button:has-text("Create Project")');
  await expect(page.getByText("/atg-knowledge · 0 docs")).toBeVisible();

  // 4. Upload a markdown document
  const v1Content = "# ATG Notes v1\nInitial PostgreSQL + Qdrant setup.\n";
  await page.setInputFiles("#document-upload-input", {
    name: "atg_notes.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(v1Content, "utf-8"),
  });
  await page.fill("#document-title", "ATG Design Notes");
  await page.click('button:has-text("Upload Document")');

  // Verify table row, project count increment, automatic background indexing, chunks, and live preview
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await expect(page.locator("tbody")).toContainText("ATG Design Notes");
  await expect(page.locator("tbody")).toContainText("indexed", { timeout: 10_000 });
  await expect(page.getByText("/atg-knowledge · 1 docs")).toBeVisible();
  await expect(page.locator("pre")).toContainText("Initial PostgreSQL + Qdrant setup.");
  await expect(page.getByText("Parsed Chunks & Sections (1)")).toBeVisible({ timeout: 10_000 });

  // 5. Attempting duplicate upload inside same project shows 409 Conflict alert
  await page.setInputFiles("#document-upload-input", {
    name: "atg_notes_dup.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(v1Content, "utf-8"),
  });
  await page.click('button:has-text("Upload Document")');
  await expect(page.getByText("A document with identical content already exists")).toBeVisible();

  // 6. Upload v2 revision inside the Document Inspector -> replaces indexed chunks
  const v2Content = "# ATG Notes v2\nAdded Neo4j GraphRAG and ticket ATG-2099.\n";
  await page.setInputFiles("#upload-new-version-input", {
    name: "atg_notes.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(v2Content, "utf-8"),
  });
  await expect(page.getByText("Uploaded version v2.")).toBeVisible();
  await expect(page.locator("pre")).toContainText("Added Neo4j GraphRAG and ticket ATG-2099.");
  await expect(page.getByText("Version History (2)")).toBeVisible();
  await expect(page.locator("tbody")).toContainText("indexed", { timeout: 10_000 });

  // 7. Search indexed document content inside Knowledge Library (hybrid & lexical modes)
  await page.fill('input[aria-label="Search indexed content"]', "ATG-2099");
  await page.click('button:has-text("Search Content")');
  await expect(page.getByText(/1 match for .*ATG-2099/)).toBeVisible();
  await expect(page.getByText("ATG Notes v2").first()).toBeVisible();

  await page.selectOption('select[aria-label="Search retrieval mode"]', "lexical");
  await expect(page.getByText("Lexical", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/Rerank: heuristic/)).toBeVisible();

  // 8. Trigger Re-index and verify status returns to indexed
  await page.click('button:has-text("Re-index")');
  await expect(page.getByText("Re-indexing queued.")).toBeVisible();
  await expect(page.locator("tbody")).toContainText("indexed", { timeout: 10_000 });

  // 9. Delete document and verify cleanup
  await page.click('button:has-text("Delete")');
  await page.click('button:has-text("Confirm Delete")');
  await expect(page.getByText("No documents found")).toBeVisible();
  await expect(page.getByText("/atg-knowledge · 0 docs")).toBeVisible();
});
