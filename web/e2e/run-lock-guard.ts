import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { isWithin } from "./evidence-root.ts";

export const RUN_LOCK_FD_ENV = "PATROLX_RUN_LOCK_FD";
export const RUN_LOCK_TOKEN_ENV = "PATROLX_RUN_LOCK_TOKEN";
export const RUN_LOCK_PATH_ENV = "PATROLX_RUN_LOCK_PATH";

const TOKEN_PATTERN = /^[0-9a-f]{64}$/;

export class RunLockGuardError extends Error {}

export interface InheritedRunLock {
  fd: number;
  token: string;
  path: string;
}

function defaultRepoRoot(): string {
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
}

/**
 * 校验并复用 T003A 父进程继承的运行锁。
 * 只读锁文件并比对令牌/路径，不重新建锁，也不释放父进程 FD。
 */
export function requireInheritedRunLock(
  env: NodeJS.ProcessEnv = process.env,
  repoRoot?: string,
): InheritedRunLock {
  const root = path.resolve(repoRoot ?? defaultRepoRoot());
  const fdRaw = (env[RUN_LOCK_FD_ENV] ?? "").trim();
  const token = (env[RUN_LOCK_TOKEN_ENV] ?? "").trim();
  const lockPathRaw = (env[RUN_LOCK_PATH_ENV] ?? "").trim();

  if (!fdRaw || !/^\d+$/.test(fdRaw)) {
    throw new RunLockGuardError("运行锁缺少或无效的 FD");
  }
  if (!TOKEN_PATTERN.test(token)) {
    throw new RunLockGuardError("运行锁缺少或格式无效的令牌");
  }
  if (!lockPathRaw) {
    throw new RunLockGuardError("运行锁缺少锁文件路径");
  }
  if (!path.isAbsolute(lockPathRaw)) {
    throw new RunLockGuardError(`运行锁文件路径必须是绝对路径：${lockPathRaw}`);
  }

  const lockPath = path.resolve(lockPathRaw);
  if (isWithin(lockPath, root)) {
    throw new RunLockGuardError(`运行锁文件必须位于仓库外：${lockPath}`);
  }

  let payload: unknown;
  try {
    payload = JSON.parse(fs.readFileSync(lockPath, "utf8"));
  } catch {
    throw new RunLockGuardError(`运行锁文件不可读或不是有效 JSON：${lockPath}`);
  }
  if (typeof payload !== "object" || payload === null) {
    throw new RunLockGuardError("运行锁文件内容无效");
  }
  const record = payload as Record<string, unknown>;
  const recordedPath = typeof record.path === "string" ? path.resolve(record.path) : "";
  if (recordedPath !== lockPath) {
    throw new RunLockGuardError(`运行锁文件路径不匹配：${lockPath}`);
  }
  if (record.token !== token) {
    throw new RunLockGuardError("运行锁令牌不匹配");
  }
  return { fd: Number(fdRaw), token, path: lockPath };
}
