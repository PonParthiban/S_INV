import { NavLink, Outlet, useNavigate } from "react-router-dom";

import { useAuth } from "../context/AuthContext";
import { useHouseholds } from "../context/HouseholdContext";
import {
  ActivityIcon,
  ChevronDownIcon,
  DashboardIcon,
  HouseholdsIcon,
  InventoryIcon,
  LogoutIcon,
  PantryLogoIcon,
  ScanIcon,
  SettingsIcon,
  ShoppingCartIcon,
} from "./Icons";
import { NotificationBell } from "./NotificationBell";

const NAV_ITEMS = [
  { to: "/", label: "Dashboard", mobileLabel: "Home", icon: DashboardIcon, end: true },
  { to: "/inventory", label: "Inventory", mobileLabel: "Pantry", icon: InventoryIcon, end: false },
  { to: "/consumption", label: "Consumption", mobileLabel: "Usage", icon: ActivityIcon, end: false },
  { to: "/shopping-list", label: "Shopping", mobileLabel: "Shop", icon: ShoppingCartIcon, end: false },
  { to: "/document-scanner", label: "Scanner", mobileLabel: "Scan", icon: ScanIcon, end: false },
  { to: "/households", label: "Households", mobileLabel: "Homes", icon: HouseholdsIcon, end: false },
  { to: "/settings", label: "Settings", mobileLabel: "Settings", icon: SettingsIcon, end: false },
] as const;

export function AppShell() {
  const { user, logout } = useAuth();
  const { households, activeHousehold, setActiveHouseholdId } = useHouseholds();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate("/login", { replace: true });
  };

  return (
    <div className="min-h-dvh bg-stone-50 text-stone-900 md:flex">
      {/* Desktop Sidebar */}
      <aside className="hidden md:sticky md:top-0 md:flex md:h-dvh md:w-64 md:shrink-0 md:flex-col md:border-r md:border-stone-200/80 md:bg-white">
        <div className="flex items-center gap-2.5 border-b border-stone-100 px-5 py-5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-700 text-white shadow-sm">
            <PantryLogoIcon className="h-5 w-5" />
          </div>
          <div>
            <p className="text-sm font-bold tracking-tight text-stone-900">Smart Pantry</p>
            <p className="text-xs text-stone-500">Shared grocery inventory</p>
          </div>
        </div>

        {/* Household Switcher */}
        <div className="px-4 pt-4">
          <label
            htmlFor="sidebar-household-select"
            className="mb-1.5 block px-1 text-[11px] font-semibold tracking-wider text-stone-400 uppercase"
          >
            Active household
          </label>
          <div className="relative">
            <select
              id="sidebar-household-select"
              value={activeHousehold?.id ?? ""}
              onChange={(event) => setActiveHouseholdId(event.target.value)}
              disabled={households.length === 0}
              className="h-10 w-full appearance-none rounded-xl border border-stone-200 bg-stone-50 pr-8 pl-3 text-sm font-medium text-stone-800 transition focus:border-emerald-600 focus:bg-white focus:ring-2 focus:ring-emerald-600/20 focus:outline-none disabled:opacity-60"
            >
              {households.length === 0 ? (
                <option value="">No households yet</option>
              ) : (
                households.map((household) => (
                  <option key={household.id} value={household.id}>
                    {household.name} ({household.role})
                  </option>
                ))
              )}
            </select>
            <ChevronDownIcon className="pointer-events-none absolute top-1/2 right-2.5 h-4 w-4 -translate-y-1/2 text-stone-400" />
          </div>
        </div>

        <nav aria-label="Primary" className="mt-5 flex-1 space-y-1 px-3">
          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition ${
                  isActive
                    ? "bg-emerald-50 text-emerald-800"
                    : "text-stone-600 hover:bg-stone-100 hover:text-stone-900"
                }`
              }
            >
              <Icon className="h-5 w-5 shrink-0" />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="border-t border-stone-100 p-4">
          <div className="mb-3 flex items-center gap-3 px-1">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-sm font-semibold text-emerald-800">
              {user?.full_name.charAt(0).toUpperCase() || "U"}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-semibold text-stone-900">{user?.full_name}</p>
              <p className="truncate text-xs text-stone-500">{user?.email}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="flex h-10 w-full items-center justify-center gap-2 rounded-xl border border-stone-200 bg-white text-sm font-medium text-stone-700 transition hover:bg-stone-50 hover:text-stone-900"
          >
            <LogoutIcon className="h-4 w-4" />
            <span>Sign out</span>
          </button>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex min-h-dvh flex-1 flex-col">
        {/* Mobile Top Bar */}
        <header className="sticky top-0 z-20 flex items-center justify-between gap-3 border-b border-stone-200/80 bg-white/95 px-4 py-3 backdrop-blur-sm md:hidden">
          <div className="flex shrink-0 items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-700 text-white">
              <PantryLogoIcon className="h-4 w-4" />
            </div>
            <span className="text-sm font-bold tracking-tight text-stone-900">Smart Pantry</span>
          </div>

          {households.length > 0 && (
            <div className="relative max-w-[45%] min-w-0 flex-1">
              <select
                aria-label="Active household"
                value={activeHousehold?.id ?? ""}
                onChange={(event) => setActiveHouseholdId(event.target.value)}
                className="h-9 w-full appearance-none truncate rounded-lg border border-stone-200 bg-stone-50 pr-7 pl-2.5 text-xs font-medium text-stone-800 focus:border-emerald-600 focus:outline-none"
              >
                {households.map((household) => (
                  <option key={household.id} value={household.id}>
                    {household.name}
                  </option>
                ))}
              </select>
              <ChevronDownIcon className="pointer-events-none absolute top-1/2 right-2 h-3.5 w-3.5 -translate-y-1/2 text-stone-400" />
            </div>
          )}

          <NotificationBell />
        </header>

        {/* Desktop Top Utility Bar */}
        <div className="hidden items-center justify-end border-b border-stone-200/70 bg-white/80 px-8 py-3 backdrop-blur-sm md:flex">
          <NotificationBell />
        </div>

        <main className="mx-auto w-full max-w-6xl flex-1 px-4 pt-5 pb-24 sm:px-6 md:px-8 md:py-8">
          <Outlet />
        </main>

        {/* Mobile Bottom Navigation */}
        <nav
          aria-label="Mobile primary"
          className="pb-safe fixed inset-x-0 bottom-0 z-20 border-t border-stone-200 bg-white/95 backdrop-blur-sm md:hidden"
        >
          <div className="flex overflow-x-auto">
            {NAV_ITEMS.map(({ to, mobileLabel, icon: Icon, end }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                className={({ isActive }) =>
                  `flex min-w-[58px] flex-1 flex-col items-center gap-1 py-2.5 text-[10px] font-medium transition ${
                    isActive ? "text-emerald-700" : "text-stone-500 hover:text-stone-800"
                  }`
                }
              >
                <Icon className="h-5 w-5" />
                <span className="truncate">{mobileLabel}</span>
              </NavLink>
            ))}
          </div>
        </nav>
      </div>
    </div>
  );
}
