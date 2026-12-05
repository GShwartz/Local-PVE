// Build-time variables Vite puts on import.meta.env. Declared by hand rather than with
// `vite/client`, whose `*.module.css` declaration would clash with src/Types/css.d-OLD.ts.
interface ImportMetaEnv {
  readonly VITE_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
