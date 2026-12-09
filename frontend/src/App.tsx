import { lazy, Suspense } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { DataModeBanner } from "./components/layout/DataModeBanner";
import { Sidebar } from "./components/layout/Sidebar";
import { ErrorBoundary } from "./components/common/ErrorBoundary";

// Each page is its own chunk: the first load only downloads the page being opened.
const ValueRadarPage = lazy(() =>
  import("./pages/ValueRadarPage").then((m) => ({ default: m.ValueRadarPage }))
);
const MatchesPage = lazy(() =>
  import("./pages/MatchesPage").then((m) => ({ default: m.MatchesPage }))
);
const MatchDetailPage = lazy(() =>
  import("./pages/MatchDetailPage").then((m) => ({ default: m.MatchDetailPage }))
);
const PlayersLabPage = lazy(() =>
  import("./pages/PlayersLabPage").then((m) => ({ default: m.PlayersLabPage }))
);
const TeamsAnalyticsPage = lazy(() =>
  import("./pages/TeamsAnalyticsPage").then((m) => ({ default: m.TeamsAnalyticsPage }))
);
const PaperBettingPage = lazy(() =>
  import("./pages/PaperBettingPage").then((m) => ({ default: m.PaperBettingPage }))
);
const BotControlPage = lazy(() =>
  import("./pages/BotControlPage").then((m) => ({ default: m.BotControlPage }))
);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 20_000,
    },
  },
});

function PageFallback() {
  return (
    <div className="flex h-64 items-center justify-center text-sm text-slate-400">
      Cargando…
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <div className="min-h-screen bg-slate-950 text-slate-100">
          <Sidebar />
          <main className="lg:pl-64 min-h-screen">
            <div className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6 lg:px-8">
              <DataModeBanner />
              <ErrorBoundary>
                <Suspense fallback={<PageFallback />}>
                  <Routes>
                    <Route path="/" element={<ValueRadarPage />} />
                    <Route path="/matches" element={<MatchesPage />} />
                    <Route path="/matches/:id" element={<MatchDetailPage />} />
                    <Route path="/players" element={<PlayersLabPage />} />
                    <Route path="/teams" element={<TeamsAnalyticsPage />} />
                    <Route path="/paper-betting" element={<PaperBettingPage />} />
                    <Route path="/bot-control" element={<BotControlPage />} />
                    <Route path="*" element={<Navigate to="/" replace />} />
                  </Routes>
                </Suspense>
              </ErrorBoundary>
            </div>
          </main>
        </div>
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
