import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const fixtures = path.resolve(import.meta.dirname, "../../.localdata/e2e-fixtures");
const roomFiles = (variant: string) => {
  const dir = path.join(fixtures, `${variant}-seed1`);
  return fs.readdirSync(dir).map((f) => path.join(dir, f));
};

async function signIn(page: Page, name: string) {
  await page.goto("/");
  await page.getByLabel(/Local analyst name/).fill(name);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Companies", exact: true })).toBeVisible();
}

async function createCaseAndRun(page: Page, name: string, variant: string) {
  await page.getByRole("button", { name: "Add a company" }).click();
  const create = page.getByRole("dialog");
  await create.getByLabel("Company name").fill(name);
  await create.getByRole("button", { name: "Add company" }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await page.locator("#file-input").setInputFiles(roomFiles(variant));
  await expect(page.getByRole("button", { name: "Check this company" })).toBeEnabled({ timeout: 60_000 });
  await page.getByRole("button", { name: "Check this company" }).click();
  await expect(page.getByTestId("gate")).toBeVisible({ timeout: 90_000 });
}

test("adverse synthetic room: FAIL gate, citations open, decision and disposition recorded", async ({ page }) => {
  await signIn(page, "e2e-adverse");
  await createCaseAndRun(page, "E2E adverse", "adverse");
  await expect(page.getByText("This is a test run.")).toBeVisible();
  await expect(page.getByTestId("gate")).toHaveText("FAIL");
  await expect(page.getByRole("heading", { name: "Serious problems found" })).toBeVisible();
  // Rule codes stay out of sight until the analyst asks for them.
  await expect(page.getByText(/MATERIAL_ARR_GAP/)).toBeHidden();
  await page.getByText("Technical details").click();
  await expect(page.getByText(/MATERIAL_ARR_GAP/)).toBeVisible();

  // Open a claim, then its proof: the cited line or row is highlighted in the drawer, and closing it returns here.
  await page.getByRole("button", { name: /annual recurring revenue/ }).click();
  const quote = page.getByRole("group", { name: /page \d+$/ }).getByRole("button").first();
  await quote.click();
  const drawer = page.getByRole("dialog", { name: "Source document" });
  await expect(drawer.getByTestId("citation-highlight").first()).toBeVisible({ timeout: 30_000 });
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(quote).toBeFocused();

  await page.getByRole("button", { name: /^Issues/ }).click();
  await page.getByRole("button", { name: "I agree" }).click();
  const form = page.getByRole("form", { name: "Your answer" });
  await form.getByLabel("Why? (optional)").fill("Verified against the signed register copy.");
  await form.getByRole("button", { name: "Save answer" }).click();
  await expect(form).toBeHidden();
  await expect(page.getByText(/Verified against the signed register copy/)).toBeVisible();

  // Answers persist across a reload (server state, not client state).
  await page.reload();
  await page.getByRole("region", { name: "Already answered" }).getByRole("button").first().click();
  await expect(page.getByText(/Verified against the signed register copy/)).toBeVisible();

  await page.getByRole("button", { name: "Decision and report" }).click();
  await page.getByText("History: who did what, and when").click();
  await expect(page.getByText("Issue answered").first()).toBeVisible();
  await page.getByRole("button", { name: "Make a decision" }).click();
  const d2 = page.getByRole("dialog");
  await expect(d2.getByRole("radio", { name: /Go ahead/ })).toBeDisabled();
  await d2.getByRole("radio", { name: "Ask for more evidence" }).check();
  await d2.getByRole("button", { name: "Save decision" }).click();
  await expect(d2).toBeHidden();
  await expect(page.getByTestId("disposition")).toHaveText("Ask for more evidence");

  // The report opens as a page of its own, in plain words, with the analyst's answer in it.
  const [report] = await Promise.all([page.waitForEvent("popup"), page.getByRole("button", { name: "Open the report" }).click()]);
  await expect(report.getByRole("heading", { name: "E2E adverse" })).toBeVisible();
  await expect(report.getByRole("heading", { name: "Serious problems found" })).toBeVisible();
  await expect(report.getByText("Verified against the signed register copy.")).toBeVisible();
  await expect(report.getByText(/[A-Z]+_[A-Z]+_[A-Z]+/)).toHaveCount(0); // no rule codes
  await report.close();

  await page.getByText("Technical details").click();
  // Export: the JSON report carries the gate, the human decision and the mock flag.
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: /Download the raw data/ }).click()]);
  const record = JSON.parse(fs.readFileSync((await download.path())!, "utf8"));
  expect(record.gate).toBe("FAIL");
  expect(record.mock).toBe(true);
  expect(record.disposition).toBe("REQUEST_EVIDENCE");
  expect(record.reviews.some((r: { history: unknown[] }) => r.history.length > 0)).toBe(true);
});

test("positive synthetic room: PASS gate can be cleared; other analysts cannot see the case", async ({ page }) => {
  await signIn(page, "e2e-positive");
  await createCaseAndRun(page, "E2E positive", "positive");
  await expect(page.getByTestId("gate").first()).toHaveText("PASS");
  await page.getByRole("button", { name: "Decision and report" }).click();
  await page.getByRole("button", { name: "Make a decision" }).click();
  const d = page.getByRole("dialog");
  await d.getByRole("radio", { name: "Go ahead" }).check();
  await d.getByRole("textbox").fill("All checks passed and evidence reviewed.");
  await d.getByRole("button", { name: "Save decision" }).click();
  await expect(d).toBeHidden();
  await expect(page.getByTestId("disposition").first()).toHaveText("Go ahead");
  const runUrl = page.url();

  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn(page, "e2e-intruder");
  await expect(page.getByText("E2E positive")).toHaveCount(0);
  await page.goto(runUrl);
  await expect(page.getByText("This check could not load.")).toBeVisible();
});
