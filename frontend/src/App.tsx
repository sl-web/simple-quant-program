import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { ToastProvider } from "./components/Toast";
import { BacktestPage } from "./pages/Backtest";
import { ExecutionPage } from "./pages/Execution";
import { OverviewPage } from "./pages/Overview";
import { PositionsPage } from "./pages/Positions";
import { SignalsPage } from "./pages/Signals";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 15_000,
    },
  },
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          <Routes>
            <Route element={<Layout />}>
              <Route index element={<OverviewPage />} />
              <Route path="signals" element={<SignalsPage />} />
              <Route path="positions" element={<PositionsPage />} />
              <Route path="backtest" element={<BacktestPage />} />
              <Route path="execution" element={<ExecutionPage />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </ToastProvider>
    </QueryClientProvider>
  );
}
