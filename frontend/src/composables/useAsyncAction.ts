import { ref } from "vue";
import { useToast } from "@/composables/useToast";

export interface AsyncActionOptions {
  successMessage?: string;
  errorPrefix?: string;
  silentError?: boolean;
}

/**
 * Reusable async action state manager — eliminates repetitive try/catch/loading/toast boilerplate.
 */
export function useAsyncAction<TArgs extends unknown[], TResult>(
  fn: (...args: TArgs) => Promise<TResult>,
  options: AsyncActionOptions = {},
) {
  const loading = ref(false);
  const error = ref<string | null>(null);
  const toast = useToast();

  async function run(...args: TArgs): Promise<TResult | undefined> {
    loading.value = true;
    error.value = null;
    try {
      const result = await fn(...args);
      if (options.successMessage) {
        toast.success(options.successMessage);
      }
      return result;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      error.value = msg;
      if (!options.silentError) {
        toast.error(options.errorPrefix ? `${options.errorPrefix}${msg}` : msg);
      }
      return undefined;
    } finally {
      loading.value = false;
    }
  }

  return {
    loading,
    error,
    run,
  };
}
