import { useSessionMutation } from "@/lib/use-session-mutation";
import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  CircuitBoard,
  Code2,
  ExternalLink,
  Loader2,
  Play,
  RefreshCw,
  RotateCw,
  Square,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent } from "@/components/ui/card";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { ServiceIcon, serviceInfo, ServiceStatus } from "@/components/status";
import { api } from "@/lib/api";
import { LNMPInstallNotice } from "@/components/lnmp-install-notice";
import { PHPConfig } from "@/components/php-config";
import { ServiceManagementRepair } from "@/components/service-management-repair";
import { clock } from "@/lib/format";
import { hasNewerStableVersion } from "@/lib/service-version";
import type { Service, ServiceRelease, ComponentSnapshot } from "@/lib/types";
const actions = {
  start: { label: "启动", icon: Play },
  stop: { label: "停止", icon: Square },
  restart: { label: "重启", icon: RotateCw },
  reload: { label: "重载", icon: RefreshCw },
};
type Action = keyof typeof actions;
const releaseRangeDefinitions: Record<
  string,
  { title: string; example: string }
> = {
  nginx: { title: serviceInfo.nginx.title, example: "1 或 1.28" },
  "php-fpm": { title: serviceInfo["php-fpm"].title, example: "8 或 8.3" },
  mariadb: { title: serviceInfo.mariadb.title, example: "11 或 11.4" },
  node: { title: "Node.js", example: "22 或 22.23" },
  python3: { title: "Python 3", example: "3 或 3.13" },
};
export function Services({
  services,
  error,
  loading,
}: {
  services?: Service[];
  error?: string;
  loading: boolean;
}) {
  const [selection, setSelection] = useState<{
    service: Service;
    action: Action;
  } | null>(null);
  const actionTrigger = useRef<HTMLButtonElement | null>(null);
  const client = useQueryClient();
  const components = useQuery({
    queryKey: ["components"],
    queryFn: () => api<ComponentSnapshot>("/components"),
    refetchInterval: (query) =>
      query.state.data?.status === "loading" ? 1000 : 60000,
  });
  const refreshComponents = useSessionMutation({
    mutationFn: () =>
      api<ComponentSnapshot>("/components/refresh", { method: "POST" }),
    onSuccess: (data) => client.setQueryData(["components"], data),
    onError: (e) => toast.error(e.message),
  });
  const refreshingComponents =
    refreshComponents.isPending || components.data?.status === "loading";
  const releases = useQuery({
    queryKey: ["service-releases"],
    queryFn: () => api<Record<string, ServiceRelease>>("/services/releases"),
    refetchInterval: (query) =>
      Object.values(query.state.data ?? {}).some(
        (item) => item.status === "loading",
      )
        ? 1000
        : 60000,
  });
  const refreshReleases = useSessionMutation({
    mutationFn: () =>
      api<Record<string, ServiceRelease>>("/services/releases/refresh", {
        method: "POST",
      }),
    onSuccess: (data) => client.setQueryData(["service-releases"], data),
    onError: (e) => toast.error(e.message),
  });
  const saveRange = useSessionMutation({
    mutationFn: ({ name, range }: { name: string; range: string }) =>
      api<ServiceRelease>(`/services/releases/${name}/range`, {
        method: "PUT",
        body: JSON.stringify({ range }),
      }),
    onMutate: () => client.cancelQueries({ queryKey: ["service-releases"] }),
    onSuccess: async (data, variables) => {
      await client.cancelQueries({ queryKey: ["service-releases"] });
      client.setQueryData<Record<string, ServiceRelease>>(
        ["service-releases"],
        (previous) => ({ ...previous, [variables.name]: data }),
      );
    },
  });
  const checkingReleases =
    refreshReleases.isPending ||
    Object.values(releases.data ?? {}).some(
      (item) => item.status === "loading",
    );
  const mutation = useSessionMutation({
    mutationFn: ({ service, action }: { service: Service; action: Action }) =>
      api<{ message: string }>(`/services/${service.name}/actions/${action}`, {
        method: "POST",
      }),
    onSuccess: (result) => {
      toast.success(result.message);
      setSelection(null);
    },
    onError: (e) => toast.error(e.message),
    onSettled: () => client.invalidateQueries({ queryKey: ["services"] }),
  });
  return (
    <>
      <LNMPInstallNotice />
      <div className="page-heading">
        <div>
          <div className="eyebrow muted">SERVICE MANAGEMENT</div>
          <h1>LNMP 服务</h1>
          <p>查看运行状态，管理你的核心服务。</p>
        </div>
        <div className="service-heading-actions">
          <Dialog>
            <DialogTrigger asChild>
              <Button variant="outline" size="sm">
                <RefreshCw
                  size={14}
                  className={checkingReleases ? "animate-spin" : ""}
                />
                检查最新版本
              </Button>
            </DialogTrigger>
            <DialogContent className="service-release-dialog">
              <DialogHeader>
                <DialogTitle>版本检查与设置</DialogTitle>
                <DialogDescription>
                  可填写大版本或大版本.中版本，留空不限。保存后所有客户端共用。
                </DialogDescription>
              </DialogHeader>
              <div className="service-release-forms">
                {Object.keys(releaseRangeDefinitions)
                  .filter(
                    (name) =>
                      name === "node" ||
                      name === "python3" ||
                      services?.some((service) => service.name === name),
                  )
                  .map((name) => (
                    <ReleaseRangeEditor
                      key={name}
                      name={name}
                      range={releases.data?.[name]?.range ?? ""}
                      disabled={
                        releases.isPending ||
                        Boolean(releases.error) ||
                        refreshReleases.isPending ||
                        saveRange.isPending
                      }
                      saving={
                        saveRange.isPending &&
                        saveRange.variables?.name === name
                      }
                      onSave={(range) => saveRange.mutateAsync({ name, range })}
                    />
                  ))}
              </div>
              {releases.error && (
                <p className="service-version-error" role="alert">
                  最新版本查询失败：{releases.error.message}
                </p>
              )}
              {checkingReleases && (
                <p className="small-note" role="status">
                  正在查询最新版本…
                </p>
              )}
              <DialogFooter>
                <DialogClose asChild>
                  <Button variant="outline">关闭</Button>
                </DialogClose>
                <Button
                  disabled={
                    checkingReleases ||
                    releases.isPending ||
                    saveRange.isPending
                  }
                  onClick={() => refreshReleases.mutate()}
                >
                  <RefreshCw
                    size={14}
                    className={checkingReleases ? "animate-spin" : ""}
                  />
                  {checkingReleases ? "查询版本中…" : "检查全部版本"}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
          <Button
            variant="outline"
            size="sm"
            disabled={loading || refreshingComponents}
            onClick={() => {
              void client.invalidateQueries({ queryKey: ["services"] });
              refreshComponents.mutate();
            }}
          >
            <RefreshCw
              size={14}
              className={loading || refreshingComponents ? "animate-spin" : ""}
            />
            刷新状态
          </Button>
        </div>
      </div>
      {error && (
        <div className="notice" role="alert">
          状态更新失败：{error}。下方状态可能已过期。
        </div>
      )}
      {releases.error && (
        <div className="notice" role="alert">
          最新版本查询失败：{releases.error.message}
        </div>
      )}
      <div className="service-cards">
        {services?.map((service) => (
          <Card key={service.name} data-service={service.name}>
            <CardContent>
              <UpgradeBadge
                installed={service.version}
                release={releases.data?.[service.name]}
                failed={Boolean(
                  error || service.version_error || releases.error,
                )}
              />
              <div className="service-card-head">
                <ServiceIcon name={service.name} />
                <div className="grow">
                  <h2>{serviceInfo[service.name]?.title}</h2>
                  <p className="small-note">
                    {serviceInfo[service.name]?.subtitle}
                  </p>
                </div>
                <ServiceStatus state={service.state} />
              </div>
              <div className="service-meta">
                <span>
                  已安装版本
                  <strong className="font-mono" title={service.version_error}>
                    {service.version ||
                      (service.version_error ? "读取失败" : "读取中…")}
                  </strong>
                </span>
                <span>
                  管理方式
                  <strong>
                    {service.manager === "systemd"
                      ? "systemd"
                      : service.manager === "init"
                        ? "init 脚本"
                        : "LNMP 命令"}
                  </strong>
                </span>
                <span>
                  最近检查
                  <strong className="font-mono">
                    {service.checked_at.startsWith("0001")
                      ? "等待检查"
                      : clock(service.checked_at)}
                  </strong>
                </span>
              </div>
              {service.version_error && (
                <p className="service-version-error">
                  版本读取失败：{service.version_error}
                </p>
              )}
              <div className="service-message">
                <span
                  className={`service-message-icon ${
                    service.state === "running"
                      ? "text-primary"
                      : "text-muted-foreground"
                  }`}
                >
                  {service.state === "running" ? (
                    <Check size={14} />
                  ) : (
                    <AlertTriangle size={14} />
                  )}
                </span>
                <span className="service-message-text">
                  {service.message || "等待状态更新"}
                </span>
              </div>
              {(service.actions.length > 0 ||
                service.name === "nginx" ||
                service.name === "php-fpm") && (
                <div className="service-actions">
                  {service.actions.map((action) => {
                    const item = actions[action as Action];
                    if (!item) return null;
                    const Icon = item.icon;
                    const unavailable =
                      service.busy ||
                      service.state === "unmanaged" ||
                      mutation.isPending ||
                      Boolean(error) ||
                      (action === "start" && service.state === "running") ||
                      ((action === "stop" || action === "reload") &&
                        service.state === "stopped");
                    return (
                      <Button
                        key={action}
                        variant="outline"
                        size="sm"
                        disabled={unavailable}
                        onClick={(event) => {
                          actionTrigger.current = event.currentTarget;
                          setSelection({ service, action: action as Action });
                        }}
                      >
                        <Icon size={13} />
                        {item.label}
                      </Button>
                    );
                  })}
                  {service.name === "nginx" && (
                    <NginxBuildInfo service={service} />
                  )}
                  {service.name === "php-fpm" && (
                    <PHPConfig
                      disabled={
                        service.busy || mutation.isPending || Boolean(error)
                      }
                    />
                  )}
                </div>
              )}
              {service.name === "nginx" && service.state === "unmanaged" && (
                <ServiceManagementRepair
                  disabled={
                    service.busy || mutation.isPending || Boolean(error)
                  }
                />
              )}
              {service.name === "redis" && (
                <p className="small-note mt-3">只读监控运行状态和版本。</p>
              )}
              <ReleaseInfo
                release={releases.data?.[service.name]}
                failed={Boolean(releases.error)}
              />
              {service.busy && <p className="small-note mt-3">正在执行操作…</p>}
            </CardContent>
          </Card>
        ))}
      </div>
      {!services?.length && (
        <Card>
          <CardContent className="large-empty">
            <CircuitBoard size={40} />
            <h2>{loading ? "正在读取服务…" : "未检测到可管理的服务"}</h2>
            <p>
              请在服务器上检查 /etc/lnmp-gopanel/services.yaml，然后重启面板。
            </p>
          </CardContent>
        </Card>
      )}
      <section
        className="programming-components"
        aria-labelledby="components-title"
      >
        <div className="component-heading">
          <h2 id="components-title">编程组件</h2>
          <p className="small-note">查看本机开发工具版本与官方最新发布。</p>
        </div>
        {(components.error || components.data?.error) && (
          <div className="notice" role="alert">
            组件版本查询失败：
            {components.error?.message || components.data?.error}
            。已有版本信息可能已过期。
          </div>
        )}
        <div className="service-cards">
          {componentDefinitions.map(({ name, title, subtitle }) => {
            const item = components.data?.items.find(
              (item) => item.name === name,
            );
            const failed = Boolean(
              components.error ||
              components.data?.error ||
              item?.status === "failed",
            );
            return (
              <Card key={name} data-component={name}>
                <CardContent>
                  <UpgradeBadge
                    installed={
                      item?.status === "ready" ? item.version : undefined
                    }
                    release={releases.data?.[name]}
                    failed={failed || Boolean(releases.error)}
                  />
                  <div className="service-card-head">
                    <span className="component-logo" aria-hidden="true">
                      <img
                        src={`/brands/${name}.svg`}
                        alt=""
                        width={36}
                        height={36}
                      />
                    </span>
                    <div className="grow">
                      <h3>{title}</h3>
                      <p className="small-note">{subtitle}</p>
                    </div>
                  </div>
                  <div className="service-meta">
                    <span>
                      已安装版本
                      <strong
                        className={
                          !item?.version &&
                          !failed &&
                          item?.status === "missing"
                            ? "font-mono component-missing"
                            : "font-mono"
                        }
                      >
                        {item?.version ||
                          (failed
                            ? "读取失败"
                            : item?.status === "missing"
                              ? "未安装"
                              : "读取中…")}
                      </strong>
                    </span>
                    <span>
                      最近检查
                      <strong className="font-mono">
                        {item?.checked_at ? clock(item.checked_at) : "等待检查"}
                      </strong>
                    </span>
                  </div>
                  {name === "phpmyadmin" &&
                    item?.status === "ready" &&
                    item.access_url &&
                    !components.error &&
                    !components.data?.error && (
                      <a
                        className="install-link mt-3"
                        href={item.access_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        打开 phpMyAdmin <ExternalLink size={14} />
                      </a>
                    )}
                  {name === "phpmyadmin" &&
                    item?.status === "ready" &&
                    !item.access_url && (
                      <p className="small-note mt-3">未找到已保存的访问地址</p>
                    )}
                  {item?.path && (
                    <p className="component-path font-mono" title={item.path}>
                      {item.path}
                    </p>
                  )}
                  {item?.error && (
                    <p className="service-version-error">
                      {item.error}
                      {item.version ? " · 显示上次成功结果" : ""}
                    </p>
                  )}
                  <ReleaseInfo
                    release={releases.data?.[name]}
                    failed={Boolean(releases.error)}
                  />
                </CardContent>
              </Card>
            );
          })}
        </div>
      </section>
      <div className="info-note" role="note">
        <AlertTriangle size={18} aria-hidden="true" />
        <div>
          <strong>服务操作会影响正在运行的网站</strong>
          <p>
            重载 Nginx 前会先检查配置。服务状态每 5
            秒刷新一次，操作完成后立即重新检查。最新稳定版从官方发布源异步查询，缓存
            6 小时；手动检查间隔至少 1 分钟。本机编程组件版本缓存 1
            分钟，手动刷新间隔至少 5 秒。
          </p>
        </div>
      </div>
      <Dialog
        open={selection !== null}
        onOpenChange={(open) => {
          if (!open && !mutation.isPending) setSelection(null);
        }}
      >
        <DialogContent
          showCloseButton={!mutation.isPending}
          onCloseAutoFocus={(event) => {
            if (
              actionTrigger.current?.isConnected &&
              !actionTrigger.current.disabled
            ) {
              event.preventDefault();
              actionTrigger.current.focus();
            }
          }}
          onEscapeKeyDown={(e) => {
            if (mutation.isPending) e.preventDefault();
          }}
          onInteractOutside={(e) => {
            if (mutation.isPending) e.preventDefault();
          }}
        >
          <DialogHeader>
            <DialogTitle>
              确认{selection && actions[selection.action].label}{" "}
              {selection && serviceInfo[selection.service.name]?.title}？
            </DialogTitle>
            <DialogDescription>
              {selection?.action === "reload"
                ? "将先执行 Nginx 配置检查，通过后才会重载服务。"
                : "该操作可能中断当前连接或网站访问，请确认操作时机。"}
              {selection?.service.name === "nginx" &&
                selection.action !== "reload" && (
                  <span className="block mt-3 text-amber-500">
                    如果面板通过此 Nginx
                    代理访问，停止或重启它会中断面板连接；停止后需要通过 SSH
                    启动 Nginx。
                  </span>
                )}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline" disabled={mutation.isPending}>
                取消
              </Button>
            </DialogClose>
            <Button
              disabled={mutation.isPending}
              variant={selection?.action === "stop" ? "destructive" : "default"}
              onClick={() => selection && mutation.mutate(selection)}
            >
              {mutation.isPending ? (
                <>
                  <Loader2 className="animate-spin" />
                  执行中…
                </>
              ) : (
                `确认${selection ? actions[selection.action].label : "操作"}`
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

const componentDefinitions = [
  { name: "phpmyadmin", title: "phpMyAdmin", subtitle: "数据库管理工具" },
  { name: "python3", title: "Python 3", subtitle: "Python 解释器" },
  { name: "go", title: "Go", subtitle: "Go 工具链" },
  { name: "node", title: "Node.js", subtitle: "JavaScript 运行时" },
  { name: "codex", title: "Codex CLI", subtitle: "OpenAI 编程工具" },
  { name: "composer", title: "Composer", subtitle: "PHP 依赖管理工具" },
];

function NginxBuildInfo({ service }: { service: Service }) {
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" className="nginx-build-trigger">
          <Code2 size={14} />
          编译信息
        </Button>
      </DialogTrigger>
      <DialogContent className="nginx-build-dialog">
        <DialogHeader>
          <DialogTitle>Nginx 编译信息</DialogTitle>
          <DialogDescription>
            nginx -V · 版本、构建环境与编译参数
          </DialogDescription>
        </DialogHeader>
        {service.version_error && (
          <p className="service-version-error" role="alert">
            读取失败：{service.version_error}
            {service.version_output ? "（显示上次成功结果）" : ""}
          </p>
        )}
        {service.version_output ? (
          <pre className="nginx-build-output" tabIndex={0}>
            {service.version_output}
          </pre>
        ) : !service.version_error ? (
          <p className="small-note" role="status">
            尚未读取编译信息，请稍后刷新状态。
          </p>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function ReleaseRangeEditor({
  name,
  range,
  disabled,
  saving,
  onSave,
}: {
  name: string;
  range: string;
  disabled: boolean;
  saving: boolean;
  onSave: (range: string) => Promise<unknown>;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState("");
  const value = draft ?? range;
  return (
    <form
      className="service-release-range"
      data-release-service={name}
      onSubmit={async (event) => {
        event.preventDefault();
        if (disabled) return;
        const scope = value.trim();
        if (
          scope &&
          !/^(0|[1-9][0-9]{0,8})(\.(0|[1-9][0-9]{0,8}))?$/.test(scope)
        ) {
          setError(
            "请填写大版本或大版本.中版本，例如 8 或 8.3；留空表示不限。",
          );
          return;
        }
        setError("");
        try {
          await onSave(scope);
          setDraft(null);
        } catch (error) {
          setError(error instanceof Error ? error.message : "版本范围保存失败");
        }
      }}
    >
      <label htmlFor={`release-range-${name}`}>
        {releaseRangeDefinitions[name].title} 版本范围
      </label>
      <div className="service-release-range-controls">
        <Input
          id={`release-range-${name}`}
          value={value}
          maxLength={19}
          placeholder={`例如 ${releaseRangeDefinitions[name].example}`}
          aria-describedby={`release-range-hint-${name}`}
          aria-invalid={Boolean(error)}
          disabled={disabled}
          onChange={(event) => {
            setDraft(event.target.value);
            setError("");
          }}
        />
        <Button type="submit" variant="outline" size="sm" disabled={disabled}>
          {saving ? "保存中…" : "保存并检查"}
        </Button>
      </div>
      <p id={`release-range-hint-${name}`} className="small-note">
        留空不限。
        {name === "nginx" && "明确填写中版本时支持 Mainline。"}
      </p>
      {error && (
        <p className="service-version-error" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

function UpgradeBadge({
  installed,
  release,
  failed,
}: {
  installed?: string;
  release?: ServiceRelease;
  failed: boolean;
}) {
  if (
    failed ||
    release?.status !== "ready" ||
    !hasNewerStableVersion(installed, release.version)
  ) {
    return null;
  }

  return (
    <span
      className="service-upgrade-badge"
      title={`可升级至 ${release.version}`}
    >
      可升级
    </span>
  );
}

function ReleaseInfo({
  release,
  failed,
}: {
  release?: ServiceRelease;
  failed: boolean;
}) {
  return (
    <div className="service-release" aria-live="polite">
      <div className="service-release-heading">
        <span>
          {release?.range ? `范围 ${release.range} 内最新版本` : "最新稳定版"}
        </span>
        <strong className="font-mono">
          {release?.version ||
            (release?.status === "failed" || failed ? "暂不可用" : "查询中…")}
        </strong>
        {release?.status === "loading" && (
          <Loader2
            size={13}
            className="animate-spin"
            aria-label="正在查询最新版本"
          />
        )}
        {(release?.source_url || release?.changelog_url) && (
          <div className="service-release-links">
            {release?.source_url && (
              <a href={release.source_url} target="_blank" rel="noreferrer">
                官方发布 <ExternalLink size={12} />
              </a>
            )}
            {release?.changelog_url && (
              <a href={release.changelog_url} target="_blank" rel="noreferrer">
                Changelog 原文 <ExternalLink size={12} />
              </a>
            )}
          </div>
        )}
      </div>
      {release?.checked_at && (
        <p className="small-note">
          查询于{" "}
          {new Date(release.checked_at).toLocaleString("zh-CN", {
            hour12: false,
          })}
          {release.status === "failed" ? " · 显示上次成功结果" : ""}
        </p>
      )}
      {release?.error && (
        <p className="service-version-error">联网查询失败：{release.error}</p>
      )}
      {release?.changelog_error && (
        <p className="service-version-error">
          Changelog 读取失败：{release.changelog_error}
        </p>
      )}
      {release?.changelog && (
        <details className="service-changelog">
          <summary>查看 {release.version} 更新日志</summary>
          <pre>{release.changelog}</pre>
        </details>
      )}
    </div>
  );
}
