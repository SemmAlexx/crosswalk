import { test, expect, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";

async function records(page: Page) {
  await page
    .getByRole("button", { name: "Connected records", exact: true })
    .click();
}
async function desk(page: Page) {
  await page.getByRole("button", { name: "Workbench", exact: true }).click();
}
async function capture(page: Page) {
  await page
    .getByRole("button", { name: "Capture changes", exact: false })
    .click();
  await expect(page.getByRole("status")).toContainText("Source page captured");
}
async function deliver(page: Page) {
  await page
    .getByRole("button", { name: "Deliver ready", exact: false })
    .click();
  await expect(page.getByRole("status")).toContainText(
    "Delivery pass finished",
  );
}
async function createCustomer(page: Page, id: string, name = "Avery Stone") {
  await records(page);
  await page
    .getByRole("button", { name: "New customer", exact: false })
    .click();
  await page.getByLabel("External ID", { exact: true }).fill(id);
  await page.getByLabel("Customer name", { exact: true }).fill(name);
  await page.getByLabel("Email", { exact: true }).fill(id + "@example.test");
  await page
    .getByLabel("Company", { exact: true })
    .fill("Original Sample Studio");
  await page
    .getByRole("button", { name: "Save source version", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await desk(page);
  await capture(page);
}
async function outcome(page: Page, id: string, state: string) {
  await page
    .getByRole("textbox", { name: "Find a record", exact: true })
    .fill(id);
  const row = page.locator("tbody tr").first();
  await expect(row.locator(".status")).toHaveText(state);
  return row;
}
async function fault(page: Page, value: string) {
  await page
    .getByRole("button", { name: "Open failure rehearsal", exact: false })
    .click();
  await page.getByLabel("CRM condition", { exact: true }).selectOption(value);
  await page
    .getByRole("button", { name: "Set rehearsal condition", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
}

test("initial backfill, exact amount mapping and repeated capture", async ({
  page,
}) => {
  await page.goto("/");
  await capture(page);
  await expect(page.locator("tbody tr")).toHaveCount(9);
  await deliver(page);
  await expect(page.locator(".summary-row")).toContainText("08");
  await outcome(page, "cu_105", "invalid");
  await capture(page);
  const response = await page.request.get("/api/systems");
  const systems = await response.json();
  expect(systems.crm.records).toHaveLength(8);
  expect(
    systems.crm.records.find((r: { id: string }) => r.id === "or_201").payload
      .amountMinor,
  ).toBe(124050);
});

test("repair invalid source, supersede old version and deliver", async ({
  page,
}) => {
  await page.goto("/");
  await records(page);
  await page
    .getByRole("button", { name: "Edit source cu_105", exact: true })
    .click();
  await page.getByLabel("Email", { exact: true }).fill("robin@example.test");
  await page
    .getByRole("button", { name: "Save source version", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await desk(page);
  await capture(page);
  await deliver(page);
  await outcome(page, "cu_105", "delivered");
  expect(
    (await (await page.request.get("/api/systems")).json()).crm.records,
  ).toHaveLength(9);
});

test("create and deliver a new customer from the actual UI", async ({
  page,
}) => {
  await page.goto("/");
  await createCustomer(page, "cu_ui_new");
  await outcome(page, "cu_ui_new", "pending");
  await deliver(page);
  const row = await outcome(page, "cu_ui_new", "delivered");
  await row.getByRole("button", { name: /Inspect event/ }).click();
  await expect(
    page.getByRole("complementary", { name: "Record comparison" }),
  ).toContainText("Exact durable CRM receipt verified.");
  await page.getByText("Verified destination receipt", { exact: true }).click();
  await expect(page.locator("pre")).toContainText("payloadHash");
});

test("lost acknowledgement reconciles its exact receipt without another write", async ({
  page,
}) => {
  await page.goto("/");
  await createCustomer(page, "cu_ui_ack");
  await fault(page, "lost_ack");
  await deliver(page);
  const row = await outcome(page, "cu_ui_ack", "uncertain");
  await row.getByRole("button", { name: /Inspect event/ }).click();
  await page
    .getByRole("button", { name: "Reconcile acknowledgement", exact: false })
    .click();
  await expect(page.getByRole("status")).toContainText("without another write");
  await outcome(page, "cu_ui_ack", "delivered");
  const snapshot = await (await page.request.get("/api/workspace")).json();
  expect(
    snapshot.operations.find(
      (o: { recordId: string }) => o.recordId === "cu_ui_ack",
    ).attempts,
  ).toBe(1);
});

test("destination edit requires a reasoned, versioned replacement review", async ({
  page,
}) => {
  await page.goto("/");
  await createCustomer(page, "cu_ui_conflict");
  await deliver(page);
  await records(page);
  await page
    .getByRole("button", { name: "Edit crm cu_ui_conflict", exact: true })
    .click();
  await page
    .getByLabel("CRM display value", { exact: true })
    .fill("Manager version");
  await page
    .getByRole("button", { name: "Save CRM edit", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page
    .getByRole("button", { name: "Edit source cu_ui_conflict", exact: true })
    .click();
  await page
    .getByLabel("Customer name", { exact: true })
    .fill("Approved source version");
  await page
    .getByRole("button", { name: "Save source version", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await desk(page);
  await capture(page);
  await deliver(page);
  const row = await outcome(page, "cu_ui_conflict", "conflict");
  await row.getByRole("button", { name: /Inspect event/ }).click();
  const panel = page.getByRole("complementary", { name: "Record comparison" });
  await expect(panel).toContainText("Manager version");
  await expect(panel).toContainText("Approved source version");
  await page
    .getByLabel("Replacement reason", { exact: true })
    .fill(
      "Approved the original synthetic source after reviewing both values.",
    );
  await page
    .getByRole("button", { name: "Review replacement", exact: true })
    .click();
  await outcome(page, "cu_ui_conflict", "pending");
  await deliver(page);
  await outcome(page, "cu_ui_conflict", "delivered");
  const systems = await (await page.request.get("/api/systems")).json();
  expect(
    systems.crm.records.find((r: { id: string }) => r.id === "cu_ui_conflict")
      .payload.displayName,
  ).toBe("Approved source version");
});

test("real reference outage is visible and a manual retry creates one record", async ({
  page,
}) => {
  await page.goto("/");
  await createCustomer(page, "cu_ui_retry");
  await fault(page, "unavailable");
  await deliver(page);
  await outcome(page, "cu_ui_retry", "retry");
  let systems = await (await page.request.get("/api/systems")).json();
  expect(
    systems.crm.records.some((r: { id: string }) => r.id === "cu_ui_retry"),
  ).toBe(false);
  await fault(page, "none");
  await deliver(page);
  await outcome(page, "cu_ui_retry", "delivered");
  systems = await (await page.request.get("/api/systems")).json();
  expect(
    systems.crm.records.filter((r: { id: string }) => r.id === "cu_ui_retry"),
  ).toHaveLength(1);
});

test("actual JSON and CSV downloads contain observed reconciliation", async ({
  page,
}) => {
  await page.goto("/");
  const jsonDownload = page.waitForEvent("download");
  await page.getByRole("link", { name: "JSON report", exact: false }).click();
  const jsonFile = await (await jsonDownload).path();
  const document = JSON.parse(await readFile(jsonFile!, "utf8"));
  expect(document.contract).toBe("crosswalk-reference-v1");
  expect(document.operations.length).toBeGreaterThan(9);
  expect(document.csrf).toBeUndefined();
  const csvDownload = page.waitForEvent("download");
  await page.getByRole("link", { name: "CSV ledger", exact: false }).click();
  const csvFile = await (await csvDownload).path();
  expect(await readFile(csvFile!, "utf8")).toContain("destination_etag");
});

test("source dialog keeps keyboard focus and Escape returns to the opener", async ({
  page,
}) => {
  await page.goto("/");
  await records(page);
  const opener = page.getByRole("button", {
    name: "New customer",
    exact: false,
  });
  await opener.click();
  const close = page.getByRole("button", {
    name: "Close source editor",
    exact: true,
  });
  await expect(close).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(
    page.getByRole("button", { name: "Save source version", exact: true }),
  ).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(close).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(opener).toBeFocused();
});

test("long record names and three views stay inside four viewport widths", async ({
  page,
}) => {
  await page.goto("/");
  await createCustomer(
    page,
    "cu_ui_long",
    "OriginalSyntheticCustomer".repeat(4),
  );
  await deliver(page);
  for (const width of [360, 390, 768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    for (const view of ["Workbench", "Connected records", "Journal"]) {
      await page.getByRole("button", { name: view, exact: true }).click();
      const sizes = await page.evaluate(() => ({
        client: document.documentElement.clientWidth,
        scroll: document.documentElement.scrollWidth,
      }));
      expect(sizes.scroll, `${view} at ${width}`).toBeLessThanOrEqual(
        sizes.client,
      );
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await desk(page);
  const row = await outcome(page, "cu_ui_long", "delivered");
  await row.getByRole("button", { name: /Inspect event/ }).click();
  await expect(
    page.getByRole("complementary", { name: "Record comparison" }),
  ).toBeInViewport();
  const sizes = await page.evaluate(() => ({
    client: document.documentElement.clientWidth,
    scroll: document.documentElement.scrollWidth,
  }));
  expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);
});

test("public viewer is labelled actual evidence and cannot mutate references", async ({
  page,
}) => {
  await page.goto("http://127.0.0.1:8919");
  await expect(
    page.getByRole("button", { name: "Capture changes", exact: false }),
  ).toBeDisabled();
  await expect(
    page.getByRole("button", { name: "Deliver ready", exact: false }),
  ).toBeDisabled();
  await expect(page.locator(".count")).toHaveText("16 of 16 observed versions");
  await outcome(page, "cu_107", "invalid");
  await records(page);
  await expect(
    page.getByRole("button", { name: "New customer", exact: false }),
  ).toBeDisabled();
  await page.getByRole("button", { name: "Journal", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "interrupted", exact: true }),
  ).toBeVisible();
});
