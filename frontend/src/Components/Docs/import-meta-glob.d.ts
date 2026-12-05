// Vite's import.meta.glob, declared by hand for the same reason as src/vite-env.d.ts (no `vite/client`).
// Only the forms the Documentation page uses.
interface ImportMetaGlobOptions {
  query?: string;
  import?: string;
}

interface ImportMeta {
  glob<T = unknown>(pattern: string | string[], options: ImportMetaGlobOptions & { eager: true }): Record<string, T>;
  glob<T = unknown>(pattern: string | string[], options?: ImportMetaGlobOptions & { eager?: false }): Record<string, () => Promise<T>>;
}
