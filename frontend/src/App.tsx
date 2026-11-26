import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { Sidebar } from "./components/layout/Sidebar";
import { BotControlPage } from "./pages/BotControlPage";
import { MatchDetailPage } from "./pages/MatchDetailPage";
import { MatchesPage } from "./pages/MatchesPage";
import { PaperBettingPage } from "./pages/PaperBettingPage";
import { PlayersLabPage } from "./pages/PlayersLabPage";
import { TeamsAnalyticsPage } from "./pages/TeamsAnalyticsPage";
import { ValueRadarPage } from "./pages/ValueRadarPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 20_000,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <div className="min-h-screen bg-slate-950 text-slate-100">
          <Sidebar />
          <main className="lg:pl-64 min-h-screen">
            <div className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6 lg:px-8">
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
            </div>
          </main>
        </div>
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
