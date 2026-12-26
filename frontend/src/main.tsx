import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ApiError } from "./api/client";
import { App } from "./App";
import { completeSignIn, isReturning, isSignedIn, onSessionChange } from "./auth";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Cached data shows at once and refreshes in the background; a few seconds of freshness makes hover prefetching count.
      staleTime: 5_000,
      gcTime: 10 * 60_000,
      retry: (n, e) => !(e instanceof ApiError && [401, 403, 404, 422].includes(e.status)) && n < 2,
      refetchOnWindowFocus: false,
    },
    mutations: { retry: false },
  },
});

// Nothing one person loaded may stay in memory for the next.
onSessionChange(() => {
  if (!isSignedIn()) queryClient.clear();
});

const root = createRoot(document.getElementById("root")!);
if (isReturning()) root.render(<div className="dd"><main className="signin"><p style={{ margin: "auto" }}>Signing you in</p></main></div>);
void completeSignIn().then(() =>
  root.render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  ),
);
