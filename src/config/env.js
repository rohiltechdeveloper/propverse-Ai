const metaEnv = import.meta.env || {};
const procEnv = typeof globalThis.process !== 'undefined' ? globalThis.process.env || {} : {};

export const ENV = {
  API_BASE_URL: metaEnv.VITE_API_BASE_URL || procEnv.VITE_API_BASE_URL || 'http://localhost:8000',
  REQUEST_TIMEOUT_MS: 15000,
};
