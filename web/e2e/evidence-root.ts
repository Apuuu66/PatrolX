import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const EVIDENCE_ROOT_ENV = "PATROLX_EVIDENCE_ROOT";

export class EvidenceRootError extends Error {}

export function repoRootFromConfig(): string {
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
}

/** target 是否位于 root 目录内（含 root 自身）。 */
export function isWithin(target: string, root: string): boolean {
  const relative = path.relative(path.resolve(root), path.resolve(target));
  return (
    relative === "" ||
    (relative !== ".." && !relative.startsWith(`..${path.sep}`) && !path.isAbsolute(relative))
  );
}

function hasDotTmpSegment(target: string): boolean {
  return path.resolve(target).split(path.sep).includes(".tmp");
}

function resolveNearestExisting(target: string): string {
  let current = target;
  const missing: string[] = [];
  for (;;) {
    try {
      const real = fs.realpathSync(current);
      return missing.length > 0 ? path.join(real, ...missing) : real;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
      const parent = path.dirname(current);
      if (parent === current) throw error;
      missing.unshift(path.basename(current));
      current = parent;
    }
  }
}

export interface ResolveEvidenceRootOptions {
  env?: NodeJS.ProcessEnv;
  repoRoot?: string;
  create?: boolean;
}

/**
 * 校验并返回仓库外 evidence root 的 canonical 路径。
 * fail-closed：缺省、相对路径、.tmp 路径段或仓库内路径都直接抛错。
 */
export function resolveEvidenceRoot(options: ResolveEvidenceRootOptions = {}): string {
  const env = options.env ?? process.env;
  const repoRoot = path.resolve(options.repoRoot ?? repoRootFromConfig());
  const raw = (env[EVIDENCE_ROOT_ENV] ?? "").trim();
  if (!raw) {
    throw new EvidenceRootError(`缺少 ${EVIDENCE_ROOT_ENV}；E2E 证据目录必须显式指定在仓库外`);
  }
  if (!path.isAbsolute(raw)) {
    throw new EvidenceRootError(`${EVIDENCE_ROOT_ENV} 必须是绝对路径：${raw}`);
  }
  const normalized = path.normalize(raw);
  if (hasDotTmpSegment(normalized)) {
    throw new EvidenceRootError(`${EVIDENCE_ROOT_ENV} 不得包含 .tmp 路径段：${normalized}`);
  }
  if (isWithin(normalized, repoRoot)) {
    throw new EvidenceRootError(`${EVIDENCE_ROOT_ENV} 必须位于仓库外：${normalized}`);
  }

  const preResolved = resolveNearestExisting(normalized);
  if (isWithin(preResolved, repoRoot)) {
    throw new EvidenceRootError(`${EVIDENCE_ROOT_ENV} 必须位于仓库外：${preResolved}`);
  }

  const create = options.create ?? true;
  if (create) {
    fs.mkdirSync(normalized, { recursive: true });
  }
  const canonical =
    create || fs.existsSync(normalized) ? fs.realpathSync(normalized) : normalized;
  if (isWithin(canonical, repoRoot)) {
    throw new EvidenceRootError(`${EVIDENCE_ROOT_ENV} 必须位于仓库外：${canonical}`);
  }
  return canonical;
}
