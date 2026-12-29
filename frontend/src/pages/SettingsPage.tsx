import { useNavigate } from "react-router-dom";

import { LogoutIcon } from "../components/Icons";
import { useAuth } from "../context/AuthContext";
import { useHouseholds } from "../context/HouseholdContext";

export function SettingsPage() {
  const { user, logout } = useAuth();
  const { activeHousehold, households } = useHouseholds();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate("/login", { replace: true });
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-bold tracking-tight text-stone-900">Settings</h1>
        <p className="mt-1 text-sm text-stone-500">Your profile and active session details.</p>
      </header>

      <section className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
        <h2 className="text-base font-semibold text-stone-900">Account</h2>
        <dl className="mt-4 space-y-3 text-sm">
          <div className="flex flex-col justify-between gap-1 border-b border-stone-100 pb-3 sm:flex-row">
            <dt className="text-stone-500">Full name</dt>
            <dd className="font-medium text-stone-900">{user?.full_name}</dd>
          </div>
          <div className="flex flex-col justify-between gap-1 border-b border-stone-100 pb-3 sm:flex-row">
            <dt className="text-stone-500">Email</dt>
            <dd className="font-medium text-stone-900">{user?.email}</dd>
          </div>
          <div className="flex flex-col justify-between gap-1 sm:flex-row">
            <dt className="text-stone-500">Member since</dt>
            <dd className="font-medium text-stone-900">
              {user?.created_at
                ? new Date(user.created_at).toLocaleDateString(undefined, {
                    year: "numeric",
                    month: "long",
                    day: "numeric",
                  })
                : "—"}
            </dd>
          </div>
        </dl>
      </section>

      <section className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
        <h2 className="text-base font-semibold text-stone-900">Pantry overview</h2>
        <dl className="mt-4 space-y-3 text-sm">
          <div className="flex flex-col justify-between gap-1 border-b border-stone-100 pb-3 sm:flex-row">
            <dt className="text-stone-500">Active household</dt>
            <dd className="font-medium text-stone-900">
              {activeHousehold ? `${activeHousehold.name} (${activeHousehold.role})` : "None"}
            </dd>
          </div>
          <div className="flex flex-col justify-between gap-1 sm:flex-row">
            <dt className="text-stone-500">Households joined</dt>
            <dd className="font-medium text-stone-900">{households.length}</dd>
          </div>
        </dl>
      </section>

      <section className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
        <h2 className="text-base font-semibold text-stone-900">Session</h2>
        <p className="mt-1 text-sm text-stone-500">
          Sign out of Smart Pantry on this device and clear your saved token.
        </p>
        <button
          type="button"
          onClick={handleLogout}
          className="mt-4 inline-flex h-11 items-center justify-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-5 text-sm font-semibold text-rose-700 transition hover:bg-rose-100"
        >
          <LogoutIcon className="h-4 w-4" />
          Sign out
        </button>
      </section>
    </div>
  );
}
