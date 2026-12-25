"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { translate, type DictKey, type Locale } from "@/lib/i18n";

export type Theme = "light" | "dark";

interface AppContextValue {
  locale: Locale;
  dir: "rtl" | "ltr";
  isRtl: boolean;
  setLocale: (locale: Locale) => void;
  toggleLocale: () => void;
  t: (key: DictKey) => string;
  theme: Theme;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
  mounted: boolean;
}

const AppContext = createContext<AppContextValue | null>(null);

const LOCALE_KEY = "nexusiq-locale";
const THEME_KEY = "nexusiq-theme";

export function Providers({ children }: { children: ReactNode }) {
  const [locale, setLocale] = useState<Locale>("fa");
  const [theme, setTheme] = useState<Theme>("dark");
  const [mounted, setMounted] = useState(false);

  // Read persisted preferences once on the client.
  useEffect(() => {
    const savedLocale = window.localStorage.getItem(LOCALE_KEY);
    if (savedLocale === "fa" || savedLocale === "en") setLocale(savedLocale);
    const savedTheme = window.localStorage.getItem(THEME_KEY);
    if (savedTheme === "light" || savedTheme === "dark") setTheme(savedTheme);
    setMounted(true);
  }, []);

  useEffect(() => {
    const el = document.documentElement;
    el.lang = locale;
    el.dir = locale === "fa" ? "rtl" : "ltr";
  }, [locale]);

  useEffect(() => {
    const el = document.documentElement;
    el.dataset.theme = theme;
    el.style.colorScheme = theme;
  }, [theme]);

  useEffect(() => {
    if (mounted) window.localStorage.setItem(LOCALE_KEY, locale);
  }, [locale, mounted]);

  useEffect(() => {
    if (mounted) window.localStorage.setItem(THEME_KEY, theme);
  }, [theme, mounted]);

  const toggleLocale = useCallback(() => setLocale((l) => (l === "fa" ? "en" : "fa")), []);
  const toggleTheme = useCallback(() => setTheme((t) => (t === "dark" ? "light" : "dark")), []);
  const t = useCallback((key: DictKey) => translate(locale, key), [locale]);

  const value = useMemo<AppContextValue>(
    () => ({
      locale,
      dir: locale === "fa" ? "rtl" : "ltr",
      isRtl: locale === "fa",
      setLocale,
      toggleLocale,
      t,
      theme,
      setTheme,
      toggleTheme,
      mounted,
    }),
    [locale, t, theme, toggleLocale, toggleTheme, mounted],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside <Providers>");
  return ctx;
}

export function useI18n() {
  const { locale, dir, isRtl, setLocale, toggleLocale, t } = useApp();
  return { locale, dir, isRtl, setLocale, toggleLocale, t };
}

export function useTheme() {
  const { theme, setTheme, toggleTheme } = useApp();
  return { theme, setTheme, toggleTheme };
}
