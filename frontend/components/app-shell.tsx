"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import {
  Activity,
  Globe,
  LayoutDashboard,
  Menu,
  Moon,
  Sparkles,
  Sun,
  Waypoints,
  X,
} from "lucide-react";
import { getHealth } from "@/lib/api";
import { cn } from "@/lib/format";
import type { DictKey } from "@/lib/i18n";
import { useApp } from "./providers";

interface NavItem {
  href: string;
  key: DictKey;
  hintKey: DictKey;
  icon: typeof LayoutDashboard;
}

const NAV: NavItem[] = [
  { href: "/", key: "nav.overview", hintKey: "nav.overviewHint", icon: LayoutDashboard },
  { href: "/copilot", key: "nav.copilot", hintKey: "nav.copilotHint", icon: Sparkles },
  { href: "/trace", key: "nav.trace", hintKey: "nav.traceHint", icon: Waypoints },
];

function BrandMark({ small }: { small?: boolean }) {
  return (
    <span
      className={cn(
        "relative flex shrink-0 items-center justify-center rounded-2xl",
        small ? "h-9 w-9" : "h-11 w-11",
      )}
      style={{
        background: "linear-gradient(135deg, var(--nx-primary), var(--nx-primary-2))",
        boxShadow: "0 14px 30px -14px color-mix(in srgb, var(--nx-primary) 85%, transparent)",
      }}
    >
      <span
        className={cn("font-mono font-extrabold", small ? "text-base" : "text-lg")}
        style={{ color: "var(--nx-primary-ink)" }}
      >
        N
      </span>
      <span className="absolute -end-1 -top-1 h-3 w-3 rounded-full border-2 border-surface bg-gold-strong" />
    </span>
  );
}

function LanguageToggle() {
  const { locale, setLocale, t } = useApp();
  return (
    <div
      role="group"
      aria-label={t("common.language")}
      className="flex items-center rounded-xl border border-line bg-surface/60 p-1"
    >
      <Globe className="mx-1.5 h-4 w-4 text-ink-faint" />
      {(["fa", "en"] as const).map((l) => (
        <button
          key={l}
          type="button"
          aria-pressed={locale === l}
          onClick={() => setLocale(l)}
          className={cn(
            "cursor-pointer rounded-lg px-2.5 py-1 text-[11px] font-semibold transition-colors",
            locale === l ? "bg-primary text-primary-ink" : "text-ink-soft hover:text-ink",
          )}
        >
          {l === "fa" ? "FA" : "EN"}
        </button>
      ))}
    </div>
  );
}

function ThemeToggle() {
  const { theme, toggleTheme, t } = useApp();
  const nextLabel = theme === "dark" ? t("common.light") : t("common.dark");
  return (
    <button
      type="button"
      onClick={toggleTheme}
      title={nextLabel}
      aria-label={nextLabel}
      className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl border border-line bg-surface/60 text-ink-soft transition-all duration-200 hover:-translate-y-0.5 hover:bg-surface-2 hover:text-ink"
    >
      {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </button>
  );
}

type HealthState = "checking" | "ok" | "down";

/** Brand + navigation + API status — shared by the desktop sidebar and the mobile drawer. */
function SidebarContent({
  health,
  isActive,
  onNavigate,
  onClose,
}: {
  health: HealthState;
  isActive: (href: string) => boolean;
  onNavigate?: () => void;
  onClose?: () => void;
}) {
  const { t, locale } = useApp();
  return (
    <>
      <div className="flex items-center gap-3 px-5 pb-5 pt-6">
        <BrandMark />
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-extrabold leading-tight tracking-tight text-ink">NexusIQ</p>
          <p className="mt-0.5 truncate text-[11px] text-ink-faint">{t("brand.tagline")}</p>
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label={t("common.close")}
            className="flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-ink-soft transition-colors hover:bg-surface-2 hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      <nav className="flex flex-1 flex-col gap-1.5 overflow-y-auto px-3">
        {NAV.map((item) => {
          const active = isActive(item.href);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onNavigate}
              className={cn(
                "group relative flex items-center gap-3 rounded-xl px-3 py-2.5 transition-all duration-200",
                active
                  ? "bg-primary/12 text-ink shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--nx-primary)_22%,transparent)]"
                  : "text-ink-soft hover:bg-surface-2/70 hover:text-ink",
              )}
            >
              <span
                className={cn(
                  "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition-colors",
                  active ? "bg-primary text-primary-ink" : "bg-surface-2/70 text-ink-soft group-hover:text-ink",
                )}
              >
                <Icon className="h-4 w-4" />
              </span>
              <span className="min-w-0">
                <span className="block text-[13px] font-semibold leading-5">{t(item.key)}</span>
                <span className="block truncate text-[10.5px] text-ink-faint">{t(item.hintKey)}</span>
              </span>
              {active && (
                <span className="absolute inset-y-2 -start-2.5 w-1 rounded-full bg-primary" />
              )}
            </Link>
          );
        })}
      </nav>

      <div className="space-y-3 p-4">
        <div className="card-glass p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-[11px] font-medium text-ink-soft">
              <Activity className="h-3.5 w-3.5" />
              API
            </span>
            <span
              className={cn(
                "flex items-center gap-1.5 text-[11px] font-semibold",
                health === "ok" ? "text-good" : health === "down" ? "text-bad" : "text-warn",
              )}
            >
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  health === "ok" ? "bg-good" : health === "down" ? "bg-bad" : "bg-warn animate-soft-pulse",
                )}
              />
              {health === "ok"
                ? t("common.apiOnline")
                : health === "down"
                  ? t("common.apiOffline")
                  : t("common.loading")}
            </span>
          </div>
          <div className="mt-2 flex items-center justify-between gap-2 text-[10.5px] text-ink-faint">
            <span>TechStore · {locale === "fa" ? "داده مصنوعی" : "synthetic data"}</span>
            <span className="ltr font-mono">v1.0</span>
          </div>
        </div>
      </div>
    </>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname() || "/";
  const { t } = useApp();
  const [health, setHealth] = useState<HealthState>("checking");
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    const check = () => {
      getHealth()
        .then(() => alive && setHealth("ok"))
        .catch(() => alive && setHealth("down"));
    };
    check();
    const timer = window.setInterval(check, 30000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, []);

  // Close the mobile drawer on route change.
  useEffect(() => {
    setMenuOpen(false);
  }, [pathname]);

  // Escape closes the drawer; lock page scroll while it is open.
  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, [menuOpen]);

  const isActive = (href: string) => (href === "/" ? pathname === "/" : pathname.startsWith(href));
  const current = NAV.find((n) => isActive(n.href)) ?? NAV[0];

  return (
    <div className="relative min-h-dvh">
      {/* ---------------------------------------------------------- desktop sidebar */}
      <aside className="fixed inset-y-0 start-0 z-40 hidden w-64 flex-col border-e border-line bg-surface/65 backdrop-blur-xl lg:flex">
        <SidebarContent health={health} isActive={isActive} />
      </aside>

      {/* ---------------------------------------------------------- mobile drawer */}
      {menuOpen && (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true">
          <button
            type="button"
            aria-label={t("common.close")}
            onClick={() => setMenuOpen(false)}
            className="absolute inset-0 h-full w-full cursor-default bg-black/55 backdrop-blur-sm"
          />
          <div className="animate-rise absolute inset-y-0 start-0 flex w-72 max-w-[86vw] flex-col border-e border-line bg-surface shadow-card">
            <SidebarContent
              health={health}
              isActive={isActive}
              onNavigate={() => setMenuOpen(false)}
              onClose={() => setMenuOpen(false)}
            />
          </div>
        </div>
      )}

      {/* ---------------------------------------------------------- topbar */}
      <header className="sticky top-0 z-30 border-b border-line/70 bg-bg/70 backdrop-blur-xl lg:ms-64">
        <div className="flex h-16 items-center gap-2 px-4 sm:gap-3 sm:px-6 lg:px-10">
          <button
            type="button"
            onClick={() => setMenuOpen(true)}
            aria-label={t("common.menu")}
            aria-expanded={menuOpen}
            className="flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-xl border border-line bg-surface/60 text-ink-soft transition-colors hover:bg-surface-2 hover:text-ink lg:hidden"
          >
            <Menu className="h-4 w-4" />
          </button>
          <div className="flex items-center gap-2.5 lg:hidden">
            <BrandMark small />
            <span className="text-sm font-extrabold tracking-tight text-ink">NexusIQ</span>
          </div>
          <div className="hidden min-w-0 flex-col lg:flex">
            <span className="eyebrow">{t("brand.tagline")}</span>
            <span className="truncate text-sm font-semibold text-ink">{t(current.key)}</span>
          </div>
          <div className="ms-auto flex items-center gap-2">
            <LanguageToggle />
            <ThemeToggle />
          </div>
        </div>
      </header>

      {/* ---------------------------------------------------------- content */}
      <div className="relative z-10 lg:ms-64">
        <main className="mx-auto w-full max-w-[1480px] px-4 pb-28 pt-5 sm:px-6 lg:px-10 lg:pb-12 lg:pt-8">
          {children}
        </main>
      </div>

      {/* ---------------------------------------------------------- mobile nav */}
      <nav className="fixed inset-x-0 bottom-0 z-40 border-t border-line bg-surface/85 backdrop-blur-xl lg:hidden">
        <div className="mx-auto flex max-w-md items-center justify-around px-3 py-1.5">
          {NAV.map((item) => {
            const active = isActive(item.href);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "flex flex-col items-center gap-0.5 rounded-xl px-4 py-1.5 text-[10px] font-medium transition-colors",
                  active ? "text-primary" : "text-ink-faint",
                )}
              >
                <Icon className="h-5 w-5" />
                {t(item.key)}
              </Link>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
