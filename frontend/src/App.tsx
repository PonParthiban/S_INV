import { BrowserRouter, Route, Routes } from "react-router-dom";

function HomePage() {
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center px-6 py-12">
      <div className="rounded-2xl border border-stone-200 bg-white p-6 shadow-sm">
        <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
          Phase 1 Setup
        </p>
        <h1 className="mt-2 text-2xl font-bold tracking-tight text-stone-900">
          Smart Pantry
        </h1>
        <p className="mt-2 text-sm text-stone-600">
          Shared household grocery inventory. Project scaffolding is ready.
        </p>
      </div>
    </main>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<HomePage />} />
      </Routes>
    </BrowserRouter>
  );
}
