import { AccountSecurity } from "@/components/account-security";
import { LoadBoundary } from "@/components/load-boundary";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { api, logout } from "@/lib/api";
import { formatBuildTime } from "@/lib/build-info";
import {
  dismissPanelUpdate,
  setPanelUpdatesEnabled,
} from "@/lib/panel-updates";
import { SessionCancelledError } from "@/lib/session-scope";
import type { BuildInfo, Host, Service, Session } from "@/lib/types";
import { useMonitor } from "@/lib/use-monitor";
import { usePanelUpdates } from "@/lib/use-panel-updates";
import { cn } from "@/lib/utils";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Archive,
  ArrowUpCircle,
  ChevronRight,
  Clock3,
  Container,
  ExternalLink,
  FileText,
  Globe2,
  HardDrive,
  LayoutDashboard,
  Loader2,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  PanelTop,
  Pause,
  Play,
  RefreshCw,
  Server,
  Settings2,
  ShieldCheck,
  Sun,
  Tag,
  X,
} from "lucide-react";
import { Tooltip } from "radix-ui";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import {
  Navigate,
  NavLink,
  Route,
  Routes,
  useLocation,
} from "react-router-dom";
import { toast } from "sonner";
const ReleaseNotes = lazy(() =>
  import("@/components/release-notes").then((module) => ({
    default: module.ReleaseNotes,
  })),
);
const Dashboard = lazy(() =>
  import("@/pages/dashboard").then((module) => ({ default: module.Dashboard })),
);
const Services = lazy(() =>
  import("@/pages/services").then((module) => ({ default: module.Services })),
);
const LNMPInstall = lazy(() =>
  import("@/pages/lnmp-install").then((module) => ({
    default: module.LNMPInstall,
  })),
);
const System = lazy(() =>
  import("@/pages/system").then((module) => ({ default: module.System })),
);
const Storage = lazy(() =>
  import("@/pages/storage").then((module) => ({ default: module.Storage })),
);
const Vhosts = lazy(() =>
  import("@/pages/vhosts").then((module) => ({ default: module.Vhosts })),
);
const Backups = lazy(() =>
  import("@/pages/backups").then((module) => ({ default: module.Backups })),
);
const Docker = lazy(() =>
  import("@/pages/docker").then((module) => ({ default: module.Docker })),
);
const Cron = lazy(() =>
  import("@/pages/cron").then((module) => ({ default: module.Cron })),
);
const Logs = lazy(() =>
  import("@/pages/logs").then((module) => ({ default: module.Logs })),
);

type Theme = "light" | "dark";

export default function Workspace({
  session,
  theme,
  setTheme,
}: {
  session: Session;
  theme: Theme;
  setTheme: (theme: Theme) => void;
}) {
  const monitor = useMonitor(session.csrf_token);
  const updates = usePanelUpdates(session);
  const [updateOpen, setUpdateOpen] = useState(false);
  const avatarRef = useRef<HTMLButtonElement>(null);
  const panelRelease = updates.session?.release;
  const showUpdate =
    updates.enabled && panelRelease?.has_update && !updates.session?.dismissed;
  useEffect(() => {
    if (!updates.enabled) setUpdateOpen(false);
  }, [updates.enabled]);
  const { pathname } = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false),
    [loggingOut, setLoggingOut] = useState(false);
  const [logoutOpen, setLogoutOpen] = useState(false);
  const [hostnameTitle, setHostnameTitle] = useState(() => {
    try {
      return localStorage.getItem("use-hostname-title") === "true";
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem("use-hostname-title", String(hostnameTitle));
    } catch {
      // The title can still change for this visit without browser storage.
    }
  }, [hostnameTitle]);
  const [sidebarHidden, setSidebarHidden] = useState(() => {
    try {
      return localStorage.getItem("sidebar-hidden") === "true";
    } catch {
      return false;
    }
  });
  const [mobileViewport, setMobileViewport] = useState(
    () => window.matchMedia("(max-width: 720px)").matches,
  );
  useEffect(() => {
    try {
      localStorage.setItem("sidebar-hidden", String(sidebarHidden));
    } catch {
      // Navigation still works when browser storage is unavailable.
    }
  }, [sidebarHidden]);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 720px)");
    const change = () => {
      setMobileViewport(media.matches);
      setMobileOpen(false);
    };
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);
  const sidebarVisible = mobileViewport ? mobileOpen : !sidebarHidden;
  const [buildOpen, setBuildOpen] = useState(false);
  useEffect(() => {
    setBuildOpen(false);
  }, [sidebarVisible, pathname]);
  const build = useQuery({
    queryKey: ["build"],
    queryFn: () => api<BuildInfo>("/build"),
    staleTime: Infinity,
    retry: 1,
  });
  const buildVersion =
    build.data?.version || (build.isError ? "暂不可用" : "读取中…");
  const buildTime = build.data
    ? formatBuildTime(build.data.built_at)
    : build.isError
      ? "暂不可用"
      : "读取中…";
  const host = useQuery({
    queryKey: ["host"],
    queryFn: () => api<Host>("/host"),
    staleTime: Infinity,
  });
  useEffect(() => {
    document.title =
      hostnameTitle && host.data?.hostname
        ? host.data.hostname
        : "LNMP GoPanel";
    return () => {
      document.title = "LNMP GoPanel";
    };
  }, [hostnameTitle, host.data?.hostname]);
  const services = useQuery({
    queryKey: ["services"],
    queryFn: () => api<Service[]>("/services"),
    refetchInterval: 5000,
    retry: 1,
  });
  const vhostCount = useQuery({
    queryKey: ["vhost-count"],
    queryFn: () => api<{ count: number }>("/vhosts/count"),
    refetchInterval: 30000,
    retry: 1,
  });
  const stateLabels = {
    connecting: "连接中",
    live: "实时连接",
    offline: "连接中断",
    paused: "已暂停",
  };
  async function signOut() {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await logout();
    } catch (e) {
      if (!(e instanceof SessionCancelledError))
        toast.error((e as Error).message);
    } finally {
      setLoggingOut(false);
    }
  }
  return (
    <div className={cn("workspace", sidebarHidden && "sidebar-hidden")}>
      <div
        className={cn("mobile-overlay", mobileOpen && "open")}
        aria-hidden="true"
        onClick={() => setMobileOpen(false)}
      />
      <aside
        id="workspace-navigation"
        className={cn("sidebar", mobileOpen && "open")}
        aria-hidden={!sidebarVisible}
        inert={!sidebarVisible}
      >
        <div className="brand-row">
          <NavLink
            to="/"
            className="brand"
            onClick={() => setMobileOpen(false)}
          >
            <div className="brand-logo">
              <Activity size={21} />
            </div>
            <span>
              LNMP<span className="brand-secondary"> GoPanel</span>
            </span>
          </NavLink>
          <Dialog>
            <DialogTrigger asChild>
              <button
                type="button"
                className="brand-tag"
                aria-label="打开界面设置"
              >
                BETA
              </button>
            </DialogTrigger>
            <DialogContent className="interface-settings-dialog">
              <DialogHeader>
                <DialogTitle>界面设置</DialogTitle>
                <DialogDescription>
                  设置即时生效，并保存在当前浏览器。
                </DialogDescription>
              </DialogHeader>
              <div className="flex items-center justify-between gap-6 rounded-lg border p-4">
                <div className="min-w-0 space-y-2">
                  <Label
                    htmlFor="use-hostname-title"
                    className="leading-normal"
                  >
                    <PanelTop
                      size={16}
                      className="shrink-0 text-muted-foreground"
                      aria-hidden="true"
                    />
                    使用系统主机名作为网页标题
                  </Label>
                  <p
                    id="hostname-title-description"
                    className="text-sm text-muted-foreground"
                  >
                    开启后，浏览器标签页标题仅显示系统主机名。
                  </p>
                  <p className="break-all text-sm text-muted-foreground">
                    {host.data?.hostname
                      ? `当前主机名：${host.data.hostname}`
                      : host.isError
                        ? "主机名读取失败，暂时使用默认标题。"
                        : "正在读取系统主机名…"}
                  </p>
                </div>
                <Switch
                  id="use-hostname-title"
                  aria-describedby="hostname-title-description"
                  checked={hostnameTitle}
                  onCheckedChange={setHostnameTitle}
                />
              </div>
              <div className="flex items-center justify-between gap-6 rounded-lg border p-4">
                <div className="min-w-0 space-y-2">
                  <Label
                    htmlFor="check-panel-updates"
                    className="leading-normal"
                  >
                    <RefreshCw
                      size={16}
                      className="shrink-0 text-muted-foreground"
                      aria-hidden="true"
                    />
                    检查更新
                  </Label>
                  <p
                    id="panel-updates-description"
                    className="text-sm text-muted-foreground"
                  >
                    登录成功后自动检查 GitHub
                    Release，发现新版本时在头像上方提示。重新开启时立即检查一次。
                  </p>
                </div>
                <Switch
                  id="check-panel-updates"
                  aria-describedby="panel-updates-description"
                  checked={updates.enabled}
                  onCheckedChange={setPanelUpdatesEnabled}
                />
              </div>
            </DialogContent>
          </Dialog>
        </div>
        <button
          className="mobile-close"
          aria-label="关闭导航"
          onClick={() => setMobileOpen(false)}
        >
          <X size={20} />
        </button>
        <div className="sidebar-server">
          <div className="server-glyph">
            <Server size={18} />
          </div>
          <div>
            <strong>{host.data?.hostname || "本地服务器"}</strong>
            <span>
              <span
                className={cn(
                  "tiny-dot",
                  monitor.connection !== "live" && "dim",
                )}
              />
              {host.data
                ? `${host.data.platform} ${host.data.version}`
                : "本机 · Linux"}
            </span>
          </div>
        </div>
        <nav>
          {[
            { to: "/", label: "系统概览", icon: LayoutDashboard },
            { to: "/vhosts", label: "虚拟主机", icon: Globe2 },
            { to: "/backups", label: "网站备份", icon: Archive },
            { to: "/services", label: "LNMP 服务", icon: Settings2 },
            { to: "/docker", label: "Docker 管理", icon: Container },
            { to: "/storage", label: "硬盘空间", icon: HardDrive },
            { to: "/cron", label: "定时任务", icon: Clock3 },
            { to: "/logs", label: "日志读取", icon: FileText },
            { to: "/system", label: "系统信息", icon: Server },
          ].map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end
              aria-label={item.label}
              onClick={() => setMobileOpen(false)}
              className={({ isActive }) => cn("nav-item", isActive && "active")}
            >
              <item.icon size={17} />
              <span>{item.label}</span>
              {item.to === "/services" && (
                <span className="nav-count">
                  {services.data?.length ?? "—"}
                </span>
              )}
              {item.to === "/vhosts" && (
                <span className="nav-count" title={vhostCount.error?.message}>
                  {vhostCount.data?.count ?? "—"}
                </span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="sidebar-profile">
            <div className="profile-avatar">
              {showUpdate && (
                <button
                  type="button"
                  className="panel-update-notice"
                  aria-label={`发现新版本 ${panelRelease.latest_version}，查看更新日志`}
                  onClick={() => {
                    setBuildOpen(false);
                    setUpdateOpen(true);
                    dismissPanelUpdate();
                  }}
                >
                  <ArrowUpCircle size={15} aria-hidden="true" />
                  发现新版本 {panelRelease.latest_version}
                </button>
              )}
              <Tooltip.Provider delayDuration={150}>
                <Tooltip.Root
                  open={buildOpen && sidebarVisible}
                  onOpenChange={setBuildOpen}
                >
                  <Tooltip.Trigger asChild>
                    <button
                      ref={avatarRef}
                      type="button"
                      className="avatar"
                      aria-label="查看版本和构建时间"
                      onClick={(event) => {
                        event.preventDefault();
                        setBuildOpen(true);
                      }}
                    >
                      {session.username.slice(0, 1).toUpperCase()}
                    </button>
                  </Tooltip.Trigger>
                  <Tooltip.Portal>
                    <Tooltip.Content
                      className="profile-build-tooltip"
                      aria-hidden={!buildOpen || !sidebarVisible}
                      side="top"
                      align="start"
                      sideOffset={10}
                      collisionPadding={16}
                    >
                      <dl className="profile-build-info" aria-label="构建信息">
                        <div>
                          <dt>
                            <Tag size={14} aria-hidden="true" />
                            版本
                          </dt>
                          <dd className="build-version">{buildVersion}</dd>
                        </div>
                        <div>
                          <dt>
                            <Clock3 size={14} aria-hidden="true" />
                            构建时间
                          </dt>
                          <dd className="build-time">{buildTime}</dd>
                        </div>
                      </dl>
                      <Tooltip.Arrow className="profile-build-arrow" />
                    </Tooltip.Content>
                  </Tooltip.Portal>
                </Tooltip.Root>
              </Tooltip.Provider>
            </div>
            <div>
              <strong>{session.username}</strong>
              <span>系统管理员</span>
            </div>
            <div className="sidebar-profile-actions">
              <AccountSecurity username={session.username} />
              <Dialog
                open={logoutOpen}
                onOpenChange={(open) => {
                  if (!loggingOut) setLogoutOpen(open);
                }}
              >
                <DialogTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="退出登录"
                    disabled={loggingOut}
                  >
                    {loggingOut ? (
                      <Loader2 className="animate-spin" />
                    ) : (
                      <LogOut size={16} />
                    )}
                  </Button>
                </DialogTrigger>
                <DialogContent showCloseButton={!loggingOut}>
                  <DialogHeader>
                    <DialogTitle>退出登录</DialogTitle>
                    <DialogDescription>确定退出当前登录吗？</DialogDescription>
                  </DialogHeader>
                  <DialogFooter>
                    <Button
                      variant="outline"
                      disabled={loggingOut}
                      onClick={() => setLogoutOpen(false)}
                    >
                      取消
                    </Button>
                    <Button
                      disabled={loggingOut}
                      onClick={() => void signOut()}
                    >
                      {loggingOut && (
                        <Loader2
                          size={14}
                          className="animate-spin"
                          aria-hidden="true"
                        />
                      )}
                      {loggingOut ? "正在退出…" : "确认退出"}
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
            </div>
          </div>
        </div>
      </aside>
      <Dialog open={updateOpen} onOpenChange={setUpdateOpen}>
        <DialogContent
          className="panel-update-dialog"
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (sidebarVisible) avatarRef.current?.focus();
          }}
        >
          <DialogHeader>
            <DialogTitle>新版本更新日志</DialogTitle>
            <DialogDescription>
              当前版本 {panelRelease?.current_version} / 最新版本{" "}
              {panelRelease?.latest_version}
            </DialogDescription>
          </DialogHeader>
          <div className="panel-update-changelog">
            {panelRelease?.changelog ? (
              <Suspense fallback={<p role="status">正在加载更新日志…</p>}>
                <ReleaseNotes
                  content={panelRelease.changelog}
                  sourceUrl={panelRelease.release_url}
                />
              </Suspense>
            ) : (
              <p>该版本暂未提供更新日志，请查看 GitHub Release 原文。</p>
            )}
          </div>
          <DialogFooter>
            {panelRelease && (
              <Button variant="outline" asChild>
                <a
                  href={panelRelease.release_url}
                  target="_blank"
                  rel="noreferrer"
                >
                  查看 GitHub Release
                  <ExternalLink size={14} aria-hidden="true" />
                </a>
              </Button>
            )}
            <Button onClick={() => setUpdateOpen(false)}>关闭</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <Button
              variant="ghost"
              size="icon"
              className="sidebar-toggle"
              aria-label={sidebarHidden ? "显示导航" : "隐藏导航"}
              aria-controls="workspace-navigation"
              aria-expanded={!sidebarHidden}
              onClick={() => setSidebarHidden((hidden) => !hidden)}
            >
              {sidebarHidden ? <PanelLeftOpen /> : <PanelLeftClose />}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="mobile-menu"
              aria-label="打开导航"
              aria-controls="workspace-navigation"
              aria-expanded={mobileOpen}
              onClick={() => setMobileOpen(true)}
            >
              <Menu />
            </Button>
            <span>工作空间</span>
            <ChevronRight size={12} />
            <strong>{host.data?.hostname || "本地服务器"}</strong>
          </div>
          <div className="topbar-actions">
            <span
              className={cn(
                "connection-indicator",
                monitor.connection === "live" && "connected",
              )}
            >
              <span className="status-dot" />
              {stateLabels[monitor.connection]}
            </span>
            <span className="topbar-divider" />
            <Button
              variant="ghost"
              size="icon"
              aria-label={monitor.paused ? "继续实时更新" : "暂停实时更新"}
              onClick={() => monitor.setPaused(!monitor.paused)}
            >
              {monitor.paused ? <Play size={16} /> : <Pause size={16} />}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              aria-label={theme === "dark" ? "切换浅色主题" : "切换深色主题"}
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            >
              {theme === "dark" ? <Sun size={17} /> : <Moon size={17} />}
            </Button>
          </div>
        </header>
        <main className="main-content">
          <div className="page-transition" key={pathname}>
            <LoadBoundary>
              <Suspense fallback={<p role="status">正在加载页面…</p>}>
                <Routes>
                  <Route path="/lnmp/install" element={<LNMPInstall />} />
                  <Route
                    path="/"
                    element={
                      <Dashboard
                        monitor={monitor}
                        host={host.data}
                        services={services.data}
                        serviceError={services.error?.message}
                      />
                    }
                  />
                  <Route
                    path="/services"
                    element={
                      <Services
                        services={services.data}
                        error={services.error?.message}
                        loading={services.isFetching}
                      />
                    }
                  />
                  <Route
                    path="/system"
                    element={
                      <System
                        host={host.data}
                        snapshot={monitor.latest}
                        error={host.error?.message}
                      />
                    }
                  />
                  <Route path="/storage" element={<Storage />} />
                  <Route path="/vhosts" element={<Vhosts />} />
                  <Route path="/backups" element={<Backups />} />
                  <Route path="/docker" element={<Docker />} />
                  <Route path="/cron" element={<Cron />} />
                  <Route path="/logs" element={<Logs />} />
                  <Route path="*" element={<Navigate to="/" replace />} />
                </Routes>
              </Suspense>
            </LoadBoundary>
          </div>
        </main>
        <footer className="main-footer">
          <span>LNMP GoPanel</span>
          <span>
            <ShieldCheck size={13} />
            本机管理 · 会话已保护
          </span>
        </footer>
      </div>
    </div>
  );
}
