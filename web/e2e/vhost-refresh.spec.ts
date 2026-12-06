import { test, expect } from "./fixtures";
import type { VhostSnapshot } from "../src/lib/types";

test("vhosts check cached data automatically only while visible and preserve data on refresh failure", async ({
  page,
}) => {
  await page.clock.install();
  let reads = 0;
  let forced = 0;
  const state: VhostSnapshot = {
    status: "ready",
    sites: [
      {
        name: "example.conf",
        filename: "example.conf",
        domains: ["example.com"],
        enabled: true,
        listens: ["80"],
        roots: [{ configured: "/site", path: "/site", public_parent: false }],
        proxies: [],
        certificates: [],
        warnings: [],
        modified: new Date().toISOString(),
      },
    ],
    usage: {
      "/site": {
        path: "/site",
        bytes: 1024,
        updated_at: new Date().toISOString(),
      },
    },
    updated_at: new Date().toISOString(),
  };
  await page.route("**/api/v1/vhosts/count", (route) =>
    route.fulfill({ json: { count: 1 } }),
  );
  await page.route("**/api/v1/vhosts/screenshots", (route) =>
    route.fulfill({ json: { browser_available: false, items: {} } }),
  );
  await page.route("**/api/v1/vhosts", (route) => {
    reads++;
    return route.fulfill({ json: state });
  });
  await page.route("**/api/v1/vhosts/refresh", (route) => {
    forced++;
    expect(route.request().method()).toBe("POST");
    expect(route.request().headers()["x-csrf-token"]).toBeTruthy();
    state.status = "loading";
    delete state.error;
    return route.fulfill({ status: 202, json: state });
  });
  await page.goto("/vhosts");
  await page
    .getByLabel("密码", { exact: true })
    .fill("Test-Only-Panel-Password-2026");
  await page.getByRole("button", { name: "登录面板" }).click();
  await expect(page.locator(".vhost-card")).toHaveCount(1);
  await expect(page.getByText("1.0 KiB", { exact: true })).toBeVisible();
  await expect(page.locator(".overview-foot")).toContainText(
    "内存缓存 24 小时，到期自动刷新",
  );
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 100));
  const initial = reads;
  await page.clock.runFor(29_000);
  expect(reads).toBe(initial);
  state.status = "loading";
  await page.clock.runFor(1_000);
  await expect(page.getByRole("button", { name: "读取中…" })).toBeDisabled();
  expect(reads).toBe(initial + 1);
  expect(forced).toBe(0);
  await expect(page.getByText("1.0 KiB", { exact: true })).toBeVisible();

  state.status = "scanning";
  await page.clock.runFor(1_000);
  await expect(
    page.getByRole("button", { name: "统计目录中…" }),
  ).toBeDisabled();
  state.status = "failed";
  state.error = "目录统计失败，请稍后重试";
  await page.clock.runFor(1_000);
  await expect(page.getByRole("alert")).toContainText(state.error);
  await expect(page.getByText("1.0 KiB", { exact: true })).toBeVisible();
  const failed = reads;
  await page.clock.runFor(2_000);
  expect(reads).toBe(failed);

  await page.getByRole("button", { name: "刷新站点", exact: true }).click();
  await expect(page.getByRole("button", { name: "读取中…" })).toBeDisabled();
  expect(forced).toBe(1);
  state.status = "ready";
  state.usage["/site"].bytes = 2048;
  state.updated_at = "2026-12-07T12:00:00Z";
  await page.clock.runFor(1_000);
  await expect(page.getByText("2.0 KiB", { exact: true })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);

  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  const hidden = reads;
  await page.clock.runFor(90_000);
  expect(reads).toBe(hidden);
  state.usage["/site"].bytes = 4096;
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.getByText("4.0 KiB", { exact: true })).toBeVisible();
  expect(reads).toBeGreaterThan(hidden);
  await page.clock.runFor(30_000);
  await expect.poll(() => reads).toBeGreaterThan(hidden + 1);

  // Leaving the page tears down its polling; returning checks the cache again.
  await page.evaluate(() => {
    window.history.pushState({}, "", "/services");
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(
    page.getByRole("heading", { name: "LNMP 服务", exact: true }),
  ).toBeVisible();
  const away = reads;
  await page.clock.runFor(90_000);
  expect(reads).toBe(away);
  await page.evaluate(() => {
    window.history.pushState({}, "", "/vhosts");
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(page.locator(".vhost-card")).toHaveCount(1);
  await expect.poll(() => reads).toBeGreaterThan(away);
  expect(forced).toBe(1);
});
