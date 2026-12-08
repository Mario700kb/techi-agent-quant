import { QueryClient, type DefaultedQueryObserverOptions, type QueryObserverOptions } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { applyQueryPolicy } from "./queryPolicy";

/**
 * The dashboard's query client. Defaults as before (AQ #16 retry rules, 5 s stale time, focus
 * refetch), plus the polling policy (lib/queryPolicy.ts) applied after the caller's options.
 */
class PolicyQueryClient extends QueryClient {
  // The generic signature is QueryClient's; the policy only touches refetchInterval / staleTime.
  override defaultQueryOptions(options: any): any {
    if ((options as { _defaulted?: boolean })._defaulted) return options;
    return applyQueryPolicy(super.defaultQueryOptions(options as QueryObserverOptions) as DefaultedQueryObserverOptions);
  }
}

export function createQueryClient(overrides: { retry?: false } = {}): QueryClient {
  return new PolicyQueryClient({
    defaultOptions: {
      queries: {
        // AQ #16: a 503 "database busy" is retried a little later (the server said so); other errors once
        retry: overrides.retry ?? ((failures, error) => failures < (error instanceof ApiError && error.status === 503 ? 3 : 1)),
        retryDelay: (attempt, error) => (error instanceof ApiError && error.status === 503 ? 2_000 * (attempt + 1) : 1_000),
        refetchOnWindowFocus: true,
        // No interval fetch while the tab is hidden (TanStack's default, stated on purpose).
        refetchIntervalInBackground: false,
        staleTime: 5_000,
      },
    },
  });
}
