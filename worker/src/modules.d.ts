// What the Workers platform provides when it loads the bundle (see wrangler.toml).
declare module "*.wasm" {
  const module: WebAssembly.Module;
  export default module;
}
declare module "cloudflare:workers" {
  export const env: Record<string, unknown>;
}
