import { z } from "zod";

/**
 * All configuration the Node service needs, validated once at startup.
 * Secrets are read only by the backend process and are never exposed to the
 * browser. Production refuses to start unless signed-cookie authentication is enabled.
 */
const emptyToUndefined = (value: unknown) =>
  typeof value === "string" && value.trim() === "" ? undefined : value;

const envSchema = z.object({
  NODE_ENV: z.enum(["development", "test", "production"]).default("development"),
  API_PORT: z.coerce.number().int().positive().default(8000),
  LOG_LEVEL: z.enum(["fatal", "error", "warn", "info", "debug", "trace"]).default("info"),
  // Public browser origin used to reject cross-site state-changing requests.
  PUBLIC_ORIGIN: z.preprocess(
    emptyToUndefined,
    z.string().url().refine(value => new URL(value).origin === value, "PUBLIC_ORIGIN must contain only scheme, host and optional port").optional()
  ),
  // Number of trusted reverse-proxy hops in front of the API (for client IP and secure cookies).
  TRUST_PROXY_HOPS: z.coerce.number().int().min(0).max(10).default(0),

  DATABASE_URL: z.string().min(1, "DATABASE_URL is required"),
  STORAGE_ROOT: z.string().min(1, "STORAGE_ROOT is required"),
  MAX_FILE_SIZE_BYTES: z.coerce.number().int().positive().default(52_428_800),
  MAX_FILES_PER_UPLOAD: z.coerce.number().int().positive().default(10),
  // Aggregate multipart request size; complements the per-file and file-count limits.
  MAX_UPLOAD_BODY_BYTES: z.coerce.number().int().positive().default(104_857_600),

  PROFILER_BASE_URL: z.string().url("PROFILER_BASE_URL must be a valid URL"),
  PROFILER_TIMEOUT_MS: z.coerce.number().int().positive().default(5000),

  GEMINI_API_KEY: z.preprocess(emptyToUndefined, z.string().optional()),
  GEMINI_TIMEOUT_MS: z.coerce.number().int().positive().default(30000),

  // Retrieval tuning. All values have safe defaults for local development.
  RAG_RERANK_ENABLED: z.preprocess(
    value => value === undefined || value === "" ? "true" : value,
    z.enum(["true", "false"]).transform(value => value === "true")
  ),
  RAG_RETRIEVAL_CANDIDATES: z.coerce.number().int().min(5).max(100).default(25),
  RAG_TOP_K: z.coerce.number().int().min(1).max(20).default(5),
  RAG_MIN_SIMILARITY: z.coerce.number().min(-1).max(1).default(0.2),
  RAG_HISTORY_MESSAGES: z.coerce.number().int().min(0).max(20).default(8),
  // Bound embedding requests for one uploaded document to protect provider
  // quotas and prevent unexpectedly long synchronous indexing requests.
  RAG_MAX_DOCUMENT_CHUNKS: z.coerce.number().int().min(1).max(1000).default(250),
  RAG_EMBEDDING_CONCURRENCY: z.coerce.number().int().min(1).max(8).default(3),

  AUTH_ENABLED: z.preprocess(
    value => value === undefined || value === "" ? "false" : value,
    z.enum(["true", "false"]).transform(value => value === "true")
  ),
  AUTH_ALLOW_REGISTRATION: z.preprocess(
    value => value === undefined || value === "" ? "true" : value,
    z.enum(["true", "false"]).transform(value => value === "true")
  ),
  AUTH_ADMIN_EMAIL: z.preprocess(emptyToUndefined, z.string().email().optional().transform(value => value?.toLowerCase())),
  // Format: 32 hex chars of salt, colon, 128 hex chars of scrypt hash.
  AUTH_ADMIN_PASSWORD_HASH: z.preprocess(
    emptyToUndefined,
    z.string().regex(/^[a-fA-F0-9]{32}:[a-fA-F0-9]{128}$/).optional()
  ),
  AUTH_COOKIE_SECRET: z.preprocess(emptyToUndefined, z.string().min(32).optional()),
}).superRefine((value, context) => {
  if (value.MAX_UPLOAD_BODY_BYTES < value.MAX_FILE_SIZE_BYTES) {
    context.addIssue({ code: z.ZodIssueCode.custom, path: ["MAX_UPLOAD_BODY_BYTES"], message: "MAX_UPLOAD_BODY_BYTES must be at least MAX_FILE_SIZE_BYTES." });
  }
  if (value.NODE_ENV === "production" && !value.AUTH_ENABLED) {
    context.addIssue({ code: z.ZodIssueCode.custom, path: ["AUTH_ENABLED"], message: "Set AUTH_ENABLED=true in production." });
  }
  if (value.NODE_ENV === "production") {
    if (!value.PUBLIC_ORIGIN || new URL(value.PUBLIC_ORIGIN).protocol !== "https:") {
      context.addIssue({ code: z.ZodIssueCode.custom, path: ["PUBLIC_ORIGIN"], message: "Set PUBLIC_ORIGIN to the exact HTTPS origin used by the browser." });
    }
    if (value.TRUST_PROXY_HOPS < 1) {
      context.addIssue({ code: z.ZodIssueCode.custom, path: ["TRUST_PROXY_HOPS"], message: "Set TRUST_PROXY_HOPS to the actual number of trusted reverse proxies." });
    }
  }
  if (value.AUTH_ENABLED) {
    // User registration is the primary authentication flow. Optional legacy
    // admin credentials remain supported for existing local installations.
    if (!value.AUTH_COOKIE_SECRET) {
      context.addIssue({ code: z.ZodIssueCode.custom, path: ["AUTH_COOKIE_SECRET"], message: "A random cookie signing secret of at least 32 characters is required." });
    }
  }
});

export type AppConfig = z.infer<typeof envSchema>;

function loadConfig(): AppConfig {
  const result = envSchema.safeParse(process.env);

  if (!result.success) {
    console.error("\n✗ Invalid environment configuration:\n");
    for (const issue of result.error.issues) {
      console.error("  - " + (issue.path.join(".") || "(root)") + ": " + issue.message);
    }
    console.error("\nCheck your .env file against .env.example.\n");
    process.exit(1);
  }

  return result.data;
}

export const config = loadConfig();
