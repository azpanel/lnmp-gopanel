import { test, expect } from "./fixtures";

test("database binary choices follow host architecture and glibc", async ({
  page,
}) => {
  const hosts = [
    {
      architecture: "amd64",
      glibc_version: "2.28",
      mysql: true,
      mariadb: true,
    },
    {
      architecture: "amd64",
      glibc_version: "2.27",
      mysql: false,
      mariadb: true,
    },
    {
      architecture: "arm64",
      glibc_version: "2.36",
      mysql: true,
      mariadb: false,
    },
    {
      architecture: "386",
      glibc_version: "2.36",
      mysql: false,
      mariadb: false,
    },
    {
      architecture: "amd64",
      glibc_version: undefined,
      mysql: false,
      mariadb: true,
    },
  ];
  let host = hosts[0];
  const id = "33333333-3333-4333-8333-333333333333";
  await page.route("**/api/v1/lnmp-installation", (route) =>
    route.fulfill({
      json: {
        installed: false,
        blocked: [],
        job: {
          id,
          status: "ready",
          phase: "等待安装选项",
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
          options: {
            revision: "a".repeat(40),
            architecture: host.architecture,
            glibc_version: host.glibc_version,
            ipv4: "192.0.2.1",
            default_database: 11,
            default_php: 14,
            default_allocator: 1,
            databases: [
              { id: 11, name: "MySQL 8.4.13.1 LTS" },
              { id: 12, name: "MariaDB 11.4.14 LTS" },
              { id: 13, name: "MariaDB 11.8.10 LTS" },
            ],
            php: [{ id: 14, name: "PHP 8.3.37" }],
            modules: [],
          },
        },
      },
    }),
  );
  await page.route(`**/api/v1/lnmp-installation/jobs/${id}/events*`, (route) =>
    route.abort(),
  );
  await page.route(`**/api/v1/lnmp-installation/jobs/${id}/logs*`, (route) =>
    route.fulfill({ json: { lines: [], cursor: 0, more: false } }),
  );
  await page.goto("/lnmp/install");
  await page
    .getByLabel("密码", { exact: true })
    .fill("Test-Only-Panel-Password-2026");
  await page.getByRole("button", { name: "登录面板" }).click();
  await expect(page.getByRole("heading", { name: "安装配置" })).toBeVisible();
  for (const nextHost of hosts) {
    host = nextHost;
    await page.reload();
    const database = page.getByRole("combobox", {
      name: "数据库",
      exact: true,
    });
    const method = page.getByRole("combobox", {
      name: "数据库安装方式",
      exact: true,
    });
    await expect(database).toContainText("MySQL 8.4.13.1");
    await expect(method).toContainText(
      host.mysql ? "通用二进制包" : "源码编译",
    );
    await method.click();
    await expect(
      page.getByRole("option", { name: "通用二进制包", exact: true }),
    ).toHaveCount(host.mysql ? 1 : 0);
    await page.keyboard.press("Escape");
    for (const version of ["MariaDB 11.4.14 LTS", "MariaDB 11.8.10 LTS"]) {
      await database.click();
      await page.getByRole("option", { name: version, exact: true }).click();
      await expect(method).toContainText(
        host.mariadb ? "通用二进制包" : "源码编译",
      );
      await method.click();
      await expect(
        page.getByRole("option", { name: "通用二进制包", exact: true }),
      ).toHaveCount(host.mariadb ? 1 : 0);
      await page.keyboard.press("Escape");
    }
  }
});
