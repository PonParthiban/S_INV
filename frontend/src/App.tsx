import { Suspense, lazy } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "./components/AppShell";
import { LoadingSpinner } from "./components/EmptyState";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider } from "./context/AuthContext";
import { HouseholdProvider } from "./context/HouseholdContext";
import { NotificationProvider } from "./context/NotificationContext";
import { ToastProvider } from "./context/ToastContext";
import { DashboardPage } from "./pages/DashboardPage";
import { LoginPage } from "./pages/LoginPage";
import { RegisterPage } from "./pages/RegisterPage";
import { SettingsPage } from "./pages/SettingsPage";

const InventoryPage = lazy(() =>
  import("./pages/InventoryPage").then((m) => ({ default: m.InventoryPage })),
);
const ConsumptionPage = lazy(() =>
  import("./pages/ConsumptionPage").then((m) => ({ default: m.ConsumptionPage })),
);
const ShoppingListPage = lazy(() =>
  import("./pages/ShoppingListPage").then((m) => ({ default: m.ShoppingListPage })),
);
const DocumentScannerPage = lazy(() =>
  import("./pages/DocumentScannerPage").then((m) => ({ default: m.DocumentScannerPage })),
);
const PriceHistoryPage = lazy(() =>
  import("./pages/PriceHistoryPage").then((m) => ({ default: m.PriceHistoryPage })),
);
const HouseholdsPage = lazy(() =>
  import("./pages/HouseholdsPage").then((m) => ({ default: m.HouseholdsPage })),
);
const NotificationsPage = lazy(() =>
  import("./pages/NotificationsPage").then((m) => ({ default: m.NotificationsPage })),
);

function PageLoader() {
  return <LoadingSpinner label="Loading page…" />;
}

export default function App() {
  return (
    <ErrorBoundary fallbackTitle="Smart Pantry ran into an unexpected error">
      <ToastProvider>
        <AuthProvider>
          <HouseholdProvider>
            <NotificationProvider>
              <BrowserRouter>
                <Suspense fallback={<PageLoader />}>
                  <Routes>
                    <Route path="/login" element={<LoginPage />} />
                    <Route path="/register" element={<RegisterPage />} />

                    <Route element={<ProtectedRoute />}>
                      <Route element={<AppShell />}>
                        <Route path="/" element={<DashboardPage />} />
                        <Route path="/inventory" element={<InventoryPage />} />
                        <Route path="/consumption" element={<ConsumptionPage />} />
                        <Route path="/shopping-list" element={<ShoppingListPage />} />
                        <Route path="/document-scanner" element={<DocumentScannerPage />} />
                        <Route path="/prices" element={<PriceHistoryPage />} />
                        <Route path="/households" element={<HouseholdsPage />} />
                        <Route path="/notifications" element={<NotificationsPage />} />
                        <Route path="/settings" element={<SettingsPage />} />
                      </Route>
                    </Route>

                    <Route path="*" element={<Navigate to="/" replace />} />
                  </Routes>
                </Suspense>
              </BrowserRouter>
            </NotificationProvider>
          </HouseholdProvider>
        </AuthProvider>
      </ToastProvider>
    </ErrorBoundary>
  );
}
